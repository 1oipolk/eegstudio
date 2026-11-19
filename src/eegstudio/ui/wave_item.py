"""QML item that draws all channels with the Qt scene graph (one geometry node per channel).

Hard-won rules (docs/p0_findings.md section 3): never create a node with 0 vertices (it is never drawn later), call
``markVertexDataDirty`` after (re)allocating, and keep each node under 65535 vertices.
"""
from __future__ import annotations

import numpy as np
from PyQt6.QtGui import QColor
from PyQt6.QtQml import qmlRegisterType
from PyQt6.QtQuick import QQuickItem, QSGFlatColorMaterial, QSGGeometry, QSGGeometryNode, QSGNode

DEFAULT_COLORS = ["#286579", "#7a4e9c"]


class WaveItem(QQuickItem):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)
        self.verts = np.zeros((0, 0, 2), np.float32)  # (channels, vertices per channel, 2)
        self.colors: list[QColor] = []
        self.hidden: set[int] = set()

    def set_vertices(self, verts: np.ndarray, colors: list[str] | None = None, hidden=()) -> None:
        self.verts = np.ascontiguousarray(verts, np.float32)
        self.colors = [QColor(c) for c in (colors or [])]
        self.hidden = set(hidden)
        self.update()

    def _color(self, i: int) -> QColor:
        return self.colors[i % len(self.colors)] if self.colors else QColor(DEFAULT_COLORS[0])

    def _build(self) -> QSGNode:
        root = QSGNode()
        for i in range(self.verts.shape[0]):
            node = QSGGeometryNode()
            geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), self.verts.shape[1])
            geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip)
            mat = QSGFlatColorMaterial()
            mat.setColor(self._color(i))
            node.setGeometry(geo)
            node.setMaterial(mat)
            node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            root.appendChildNode(node)
        return root

    def updatePaintNode(self, old, data):
        channels, per = self.verts.shape[0], self.verts.shape[1] if self.verts.ndim == 3 else 0
        if channels == 0 or per == 0:
            if old is None:
                return None  # an absent node is fine; an empty one is never drawn again
            # Returning None here does NOT remove the node we made earlier: the old picture stayed on screen (a ghost layer that did not move with the others,
            # seen when leaving the overlay layout). Keep the nodes and collapse every vertex into one point: degenerate triangles draw nothing.
            child = old.firstChild()
            while child is not None:
                geo = child.geometry()
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = 0
                geo.markVertexDataDirty()
                child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
                child = child.nextSibling()
            return old
        root = old
        if root is None or root.childCount() != channels:
            root = self._build()
        child = root.firstChild()
        for i in range(channels):
            geo = child.geometry()
            if geo.vertexCount() != per:
                geo.allocate(per)
            if i in self.hidden:  # collapse a hidden channel into a single degenerate point
                arr = np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)
                arr[:] = 0
            else:
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = self.verts[i]
            child.material().setColor(self._color(i))
            geo.markVertexDataDirty()
            child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry | QSGNode.DirtyStateBit.DirtyMaterial)
            child = child.nextSibling()
        return root


qmlRegisterType(WaveItem, "EegStudio", 1, 0, "WaveItem")
