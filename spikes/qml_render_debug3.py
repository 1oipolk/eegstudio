import sys, numpy as np
sys.path.insert(0, 'spikes')
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickItem, QQuickWindow, QSGGeometryNode, QSGGeometry, QSGFlatColorMaterial, QSGNode
from PyQt6.QtGui import QGuiApplication, QColor
import qml_render_bench as b

MODE = sys.argv[1]

class Item(QQuickItem):
    def __init__(self, parent=None):
        super().__init__(parent); self.setFlag(QQuickItem.Flag.ItemHasContents, True); self.verts = np.array([[50,50],[350,50],[50,250],[350,250]], np.float32) if sys.argv[3:]==["init"] else np.zeros((0, 2), np.float32)
    def set_vertices(self, v): self.verts = v; self.update()
    def updatePaintNode(self, old, data):
        n = len(self.verts)
        node = old
        if node is None:
            node = QSGGeometryNode(); mat = QSGFlatColorMaterial(); mat.setColor(QColor("#286579"))
            node.setMaterial(mat); node.setFlag(QSGNode.Flag.OwnsGeometry, True); node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            node.setGeometry(QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), 0))
        if MODE == "newgeo":      # fresh geometry object every update
            geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), n)
            geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip)
            node.setGeometry(geo)
        else:                     # reuse + allocate
            geo = node.geometry(); geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip); geo.allocate(n)
        if n:
            np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = self.verts
        geo.markVertexDataDirty(); node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
        return node

app = QGuiApplication(sys.argv)
win = QQuickWindow(); win.resize(1400, 900); win.setColor(QColor("white"))
item = Item(win.contentItem()); item.setWidth(1400); item.setHeight(900); win.show()
rng = np.random.default_rng(0); out = []
RECT = np.array([[50,50],[350,50],[50,250],[350,250]], np.float32)
STRIP = np.array([[50+10*i, 400+(0 if i%2 else 100)] for i in range(40)], np.float32)
def count():
    img = win.grabWindow(); p = img.constBits(); p.setsize(img.sizeInBytes())
    a = np.frombuffer(p, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width()]
    return int((a[..., :3] < 250).any(axis=2).sum())
state = {"i": 0}
def step():
    if state["i"] > 0: print(MODE, "step", state["i"], "drawn px:", count())
    if state["i"] == 3: app.quit(); return
    which = sys.argv[2]
    v = RECT if which == "rect" else STRIP if which == "strip" else b.build_vertices((lambda p: (p, p + 40))(rng.normal(-30, 5, (4, 1400)).astype(np.float32))[0], rng.normal(10, 5, (4, 1400)).astype(np.float32), 1400, 900)
    item.set_vertices(v); state["i"] += 1
    QtCore.QTimer.singleShot(600, step)
QtCore.QTimer.singleShot(800, step); app.exec()
