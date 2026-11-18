"""Why was the benchmark screenshot blank? Minimal reproduction, prints evidence."""
import sys
import numpy as np
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickItem, QQuickWindow, QSGGeometryNode, QSGGeometry, QSGFlatColorMaterial, QSGNode
from PyQt6.QtGui import QGuiApplication, QColor

calls = dict(n=0, wrote=None, readback=None)


class Item(QQuickItem):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)

    def updatePaintNode(self, old, data):
        calls["n"] += 1
        node = old
        if node is None:
            node = QSGGeometryNode()
            geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), 4)
            geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip)
            mat = QSGFlatColorMaterial()
            mat.setColor(QColor("red"))
            node.setGeometry(geo)
            node.setMaterial(mat)
            node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            node.setFlag(QSGNode.Flag.OwnsMaterial, True)
        geo = node.geometry()
        arr = np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)
        arr[:] = [[50, 50], [350, 50], [50, 250], [350, 250]]
        calls["wrote"] = arr.copy().tolist()
        calls["readback"] = np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2).tolist()
        geo.markVertexDataDirty()
        node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
        return node


app = QGuiApplication(sys.argv)
win = QQuickWindow()
win.resize(400, 300)
win.setColor(QColor("white"))
it = Item(win.contentItem())
it.setWidth(400)
it.setHeight(300)
win.show()


def finish():
    img = win.grabWindow()
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    a = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, : img.width()]
    nonwhite = int((a[..., :3] < 250).any(axis=2).sum())
    print("updatePaintNode calls:", calls["n"])
    print("wrote  :", calls["wrote"])
    print("readback:", calls["readback"])
    print("image", img.width(), "x", img.height(), "nonwhite pixels:", nonwhite)
    img.save(sys.argv[1] if len(sys.argv) > 1 else "debug.png")
    app.quit()


QtCore.QTimer.singleShot(1500, finish)
app.exec()
