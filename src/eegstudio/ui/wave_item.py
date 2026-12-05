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
        self._node_colors: dict[int, int] = {}  # the colour each node's material has now

    def set_vertices(self, verts: np.ndarray, colors: list[str] | None = None, hidden=()) -> None:
        self.verts = np.ascontiguousarray(verts, np.float32)
        self.colors = [QColor(c) for c in (colors or [])]
        self.hidden = set(hidden)
        self.update()

    def _color(self, i: int) -> QColor:
        return self.colors[i % len(self.colors)] if self.colors else QColor(DEFAULT_COLORS[0])

    def _new_node(self, per: int) -> QSGGeometryNode:
        node = QSGGeometryNode()
        geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), per)
        geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip)
        mat = QSGFlatColorMaterial()
        mat.setColor(self._color(0))
        node.setGeometry(geo)
        node.setMaterial(mat)
        node.setFlag(QSGNode.Flag.OwnsGeometry, True)
        node.setFlag(QSGNode.Flag.OwnsMaterial, True)
        return node

    @staticmethod
    def _collapse(node) -> None:
        """Every vertex into one point: degenerate triangles draw nothing, and the node stays (an absent or empty node is never drawn again)."""
        geo = node.geometry()
        np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = 0
        geo.markVertexDataDirty()
        node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)

    def updatePaintNode(self, old, data):
        channels, per = self.verts.shape[0], self.verts.shape[1] if self.verts.ndim == 3 else 0
        if channels == 0 or per == 0:
            if old is None:
                return None
            # Returning None does NOT remove the node we made earlier: the old picture stayed on screen (a ghost layer that did not move with the others).
            child = old.firstChild()
            while child is not None:
                self._collapse(child)
                child = child.nextSibling()
            return old
        # ONE root for the life of the item. A different root returned for a different channel count used to leave the old one in the scene graph: the
        # picture of the first state (25 channels) stayed under the next state (19 channels) and could be neither scrolled nor scaled.
        if old is None:
            self._node_colors = {}  # (a new scene graph: new materials)
        root = old if old is not None else QSGNode()
        while root.childCount() < channels:
            root.appendChildNode(self._new_node(per))
        child = root.firstChild()
        for i in range(channels):
            geo = child.geometry()
            if geo.vertexCount() != per:
                geo.allocate(per)
            if i in self.hidden:  # collapse a hidden channel into a single degenerate point
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = 0
            else:
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = self.verts[i]
            geo.markVertexDataDirty()
            color = self._color(i)
            if self._node_colors.get(i) != color.rgba():  # (a material re-set every frame costs the render thread a state change per channel)
                child.material().setColor(color)
                self._node_colors[i] = color.rgba()
                child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry | QSGNode.DirtyStateBit.DirtyMaterial)
            else:
                child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
            child = child.nextSibling()
        while child is not None:  # nodes left over from a state with more channels
            self._collapse(child)
            child = child.nextSibling()
        return root



class MaskItem(QQuickItem):
    """The quality masks of one pane: every rectangle of one status in ONE geometry node (thousands of QML Rectangles per frame were the slowest part of the
    whole-recording view). ``set_rects``: {status: (n, 4) array of x, y, w, h in px}, ``colors``: {status: (QColor-like string, opacity)}."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)
        self.rects: dict[str, np.ndarray] = {}
        self.colors: dict[str, tuple[str, float]] = {}
        self.normalized = False  # x and width are fractions of the item's width (the overview bar); a 5th column is the least width in px
        self._nodes: dict[str, QSGGeometryNode] = {}
        self._mats: dict[str, QSGFlatColorMaterial] = {}

    def set_rects(self, rects: dict, colors: dict) -> None:
        self.rects, self.colors = rects, colors
        self.update()

    def _quads(self, r: np.ndarray, cap: int = 10000) -> np.ndarray:
        r = r[:cap]
        if self.normalized:
            W = max(float(self.width()), 1.0)
            least = r[:, 4] if r.shape[1] > 4 else 1.0
            r = np.stack([r[:, 0] * W, r[:, 1], np.maximum(r[:, 2] * W, least), r[:, 3]], 1)
        x0, y0, x1, y1 = r[:, 0], r[:, 1], r[:, 0] + r[:, 2], r[:, 1] + r[:, 3]
        v = np.empty((len(r), 6, 2), np.float32)
        v[:, 0], v[:, 1], v[:, 2] = np.stack([x0, y0], 1), np.stack([x1, y0], 1), np.stack([x0, y1], 1)
        v[:, 3], v[:, 4], v[:, 5] = np.stack([x1, y0], 1), np.stack([x1, y1], 1), np.stack([x0, y1], 1)
        return v.reshape(-1, 2)

    def updatePaintNode(self, old, data):
        root = old if old is not None else QSGNode()
        for status in set(self.rects) | set(self._nodes):
            r = self.rects.get(status)
            quads = self._quads(r) if r is not None and len(r) else np.zeros((6, 2), np.float32)  # a node is never empty: degenerate triangles draw nothing
            node = self._nodes.get(status)
            if node is None:
                node = self._nodes[status] = QSGGeometryNode()
                geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), len(quads))
                geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangles)
                node.setGeometry(geo)
                mat = self._mats[status] = QSGFlatColorMaterial()  # (kept: the wrapper of a material seen later through node.material() has no setColor)
                node.setMaterial(mat)
                node.setFlag(QSGNode.Flag.OwnsGeometry, True)
                node.setFlag(QSGNode.Flag.OwnsMaterial, True)
                root.appendChildNode(node)
            geo = node.geometry()
            if geo.vertexCount() != len(quads):
                geo.allocate(len(quads))
            np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = quads
            color, opacity = self.colors.get(status, ("#667789", 0.15))
            c = QColor(color)
            c.setAlphaF(opacity)
            self._mats[status].setColor(c)
            geo.markVertexDataDirty()
            node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry | QSGNode.DirtyStateBit.DirtyMaterial)
        return root


qmlRegisterType(WaveItem, "EegStudio", 1, 0, "WaveItem")
qmlRegisterType(MaskItem, "EegStudio", 1, 0, "MaskItem")
