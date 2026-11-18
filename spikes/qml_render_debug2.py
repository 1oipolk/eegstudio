import sys, numpy as np
sys.path.insert(0, 'spikes')
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickWindow
from PyQt6.QtGui import QGuiApplication, QColor
import qml_render_bench as b

app = QGuiApplication(sys.argv)
win = QQuickWindow(); win.resize(1400, 900); win.setColor(QColor("white"))
item = b.WaveItem(win.contentItem()); item.setWidth(1400); item.setHeight(900)
win.show()
rng = np.random.default_rng(0)

def nonwhite():
    img = win.grabWindow(); p = img.constBits(); p.setsize(img.sizeInBytes())
    a = np.frombuffer(p, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width()]
    return int((a[..., :3] < 250).any(axis=2).sum()), img

cases = [("1 ch, 300 px", 1, 300), ("4 ch, 1400 px", 4, 1400), ("64 ch, 1400 px", 64, 1400)]
state = {"i": 0}
def step():
    if state["i"] > 0:
        n, img = nonwhite(); name = cases[state["i"] - 1][0]
        print(f"{name:<16} vertices={len(item.verts):>7} nonwhite={n}  finite={bool(np.isfinite(item.verts).all())} "
              f"x[{item.verts[:,0].min():.0f},{item.verts[:,0].max():.0f}] y[{item.verts[:,1].min():.0f},{item.verts[:,1].max():.0f}]")
    if state["i"] == len(cases):
        app.quit(); return
    _, ch, px = cases[state["i"]]
    plo = rng.normal(-30, 5, (ch, px)).astype(np.float32); phi = plo + 40
    item.set_vertices(b.build_vertices(plo, phi, 1400, 900))
    state["i"] += 1
    QtCore.QTimer.singleShot(600, step)
QtCore.QTimer.singleShot(800, step)
app.exec()
