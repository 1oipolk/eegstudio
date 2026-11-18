"""Frame-paced benchmark: every update is triggered by the previous frame being swapped. Steady-state stats only."""
import sys, time, numpy as np
sys.path.insert(0, 'spikes')
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickWindow
from PyQt6.QtGui import QGuiApplication, QColor
import qml_render_bench as b

class Driver(QtCore.QObject):
    def __init__(self, win, item, pyr, scenarios, frames):
        super().__init__(); self.win, self.item, self.pyr, self.sc, self.frames = win, item, pyr, scenarios, frames
        self.si = 0; self.f = 0; self.swaps = []; self.build = []; self.last = None; self.res = []
        win.frameSwapped.connect(self.on_swap, QtCore.Qt.ConnectionType.QueuedConnection)
    @QtCore.pyqtSlot()
    def on_swap(self):
        now = time.perf_counter()
        if self.last is not None: self.swaps.append((now - self.last) * 1e3)
        self.last = now; self.step()
    def step(self):
        name, mode = self.sc[self.si]; f = self.f
        if mode == "pan": t0, span = 1700 + f * 0.05, 10.0
        elif mode == "zoom": span = 10 * (3600 / 10) ** ((f % 300) / 300); t0 = max(0, 1800 - span / 2)
        else: t0, span = 0.0, 3600.0
        a = time.perf_counter(); plo, phi = self.pyr.envelope(t0, t0 + span, 1400); v = b.build_vertices(plo, phi, 1400, 900)
        self.build.append((time.perf_counter() - a) * 1e3); self.item.set_vertices(v); self.f += 1
        if self.f == self.frames:
            s = np.array(self.swaps[30:]); bb = np.array(self.build[30:])
            img = self.win.grabWindow(); p = img.constBits(); p.setsize(img.sizeInBytes())
            arr = np.frombuffer(p, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width()]
            self.res.append((name, np.median(bb), np.percentile(bb, 95), np.median(s), np.percentile(s, 95), 1e3 / s.mean(), v.shape[0]*v.shape[1], int((arr[..., :3] < 250).any(axis=2).sum()), int((arr[int(img.height()*0.9):, :, :3] < 250).any(axis=2).sum())))
            self.si += 1; self.f = 0; self.swaps = []; self.build = []; self.last = None
            if self.si == len(self.sc):
                print(f"{'scenario':<20}{'build ms med/p95':>20}{'frame ms med/p95':>20}{'fps':>7}{'vertices':>10}{'drawn px':>10}{'bottom 10%':>12}")
                for r in self.res: print(f"{r[0]:<20}{r[1]:>11.1f} /{r[2]:>6.1f}{r[3]:>12.1f} /{r[4]:>6.1f}{r[5]:>7.1f}{r[6]:>10}{r[7]:>10}{r[8]:>12}")
                QGuiApplication.quit()

app = QGuiApplication(sys.argv)
x = b.synth(); pyr = b.Pyramid(x)
win = QQuickWindow(); win.resize(1400, 900); win.setColor(QColor("white"))
item = b.WaveItem(win.contentItem()); item.setWidth(1400); item.setHeight(900); win.show()
drv = Driver(win, item, pyr, [("pan 10 s", "pan"), ("zoom 10 s<->1 h", "zoom"), ("full hour", "full")], int(sys.argv[1]) if len(sys.argv) > 1 else 300)
QtCore.QTimer.singleShot(800, drv.step)
QtCore.QTimer.singleShot(150000, app.quit)
app.exec()
