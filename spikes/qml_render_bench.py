"""P0 spike: can a Python QQuickItem draw all EEG channels fast enough?

64 channels x 1 h at 250 Hz, min/max envelope drawn as ONE triangle-strip geometry node.
Pan and zoom animation; reports vertex build time and real frame intervals; saves a screenshot.
Run:  python qml_render_bench.py [out_dir]
"""
import sys, time, math
import numpy as np
from PyQt6 import QtCore, QtGui, QtQuick
from PyQt6.QtQuick import QQuickItem, QQuickWindow, QSGGeometryNode, QSGGeometry, QSGFlatColorMaterial, QSGNode
from PyQt6.QtGui import QGuiApplication, QColor

N_CH, FS, HOURS = 64, 250, 1.0
N = int(FS * 3600 * HOURS)
rng = np.random.default_rng(1)


def synth():
    t = np.arange(N, dtype=np.float32) / FS
    x = np.empty((N_CH, N), np.float32)
    for c in range(N_CH):
        x[c] = (20 * np.sin(2 * np.pi * (8 + c % 5) * t) + 8 * rng.standard_normal(N)).astype(np.float32)
    x[:, int(1800 * FS):int(1860 * FS)] *= 4  # a loud "seizure-like" minute
    return x


class Pyramid:
    """min/max pyramid, factor 4 per level."""
    def __init__(self, x):
        self.levels = [(1, x, x)]
        f = 1
        lo = hi = x
        while lo.shape[1] > 4096:
            n = (lo.shape[1] // 4) * 4
            lo = lo[:, :n].reshape(lo.shape[0], -1, 4).min(axis=2)
            hi = hi[:, :n].reshape(hi.shape[0], -1, 4).max(axis=2)
            f *= 4
            self.levels.append((f, lo, hi))

    def envelope(self, t0, t1, px):
        """Return (xs[px], lo[ch,px], hi[ch,px]) for the window; pick the coarsest level with >=2 samples/px."""
        s0, s1 = t0 * FS, t1 * FS
        want = (s1 - s0) / max(px, 1)
        level = self.levels[0]
        for lv in self.levels:
            if lv[0] <= max(want / 2, 1):
                level = lv
        f, lo, hi = level
        a, b = int(max(s0, 0) // f), int(min(s1, N) // f) + 1
        seg_lo, seg_hi = lo[:, a:b], hi[:, a:b]
        n = seg_lo.shape[1]
        edges = np.linspace(0, n, px + 1).astype(np.int64)
        edges = np.minimum(edges, n - 1)
        idx = edges[:-1]
        idx = np.maximum.accumulate(idx)
        plo = np.minimum.reduceat(seg_lo, idx, axis=1)
        phi = np.maximum.reduceat(seg_hi, idx, axis=1)
        return plo, phi


class WaveItem(QQuickItem):
    """One QSGGeometryNode per channel. A single node with > 65535 vertices is silently truncated by Qt's
    renderer (measured: ~37 % of a 179k-vertex strip was drawn), and a node created with 0 vertices is never
    drawn later. Per-channel nodes also give per-channel colour / visibility for free."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)
        self.verts = np.zeros((0, 0, 2), np.float32)  # (channels, vertices per channel, 2)

    def set_vertices(self, v):
        self.verts = v
        self.update()

    def updatePaintNode(self, old, data):
        ch = self.verts.shape[0]
        if old is None and ch == 0:
            return None
        root = old
        if root is not None and root.childCount() != ch:
            return None if ch == 0 else self._rebuild(root)
        if root is None:
            root = self._rebuild(None)
        child = root.firstChild()
        for i in range(ch):
            geo = child.geometry()
            n = self.verts.shape[1]
            geo.allocate(n)
            np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = self.verts[i]
            geo.markVertexDataDirty()
            child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
            child = child.nextSibling()
        return root

    def _rebuild(self, old):
        root = QSGNode()
        for i in range(self.verts.shape[0]):
            node = QSGGeometryNode()
            geo = QSGGeometry(QSGGeometry.defaultAttributes_Point2D(), self.verts.shape[1])
            geo.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangleStrip)
            mat = QSGFlatColorMaterial()
            mat.setColor(QColor("#286579"))
            node.setGeometry(geo)
            node.setMaterial(mat)
            node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            root.appendChildNode(node)
        return root


def build_vertices(plo, phi, width, height):
    """Triangle strip: per channel, 2 vertices per pixel column (lo, hi); degenerate joins between channels."""
    ch, px = plo.shape
    row_h = height / ch
    scale = row_h * 0.45 / 60.0  # +-60 uV -> 45 % of the row
    xs = np.linspace(0, width, px, dtype=np.float32)
    out = np.empty((ch, px * 2 + 2, 2), np.float32)
    centre = (np.arange(ch, dtype=np.float32) + 0.5) * row_h
    out[:, 1:-1:2, 0] = xs
    out[:, 2:-1:2, 0] = xs
    out[:, 1:-1:2, 1] = centre[:, None] - phi * scale
    out[:, 2:-1:2, 1] = centre[:, None] - plo * scale
    out[:, 0] = out[:, 1]
    out[:, -1] = out[:, -2]
    return out


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else "."
    app = QGuiApplication(sys.argv)
    t = time.perf_counter()
    x = synth()
    pyr = Pyramid(x)
    print(f"synth+pyramid: {time.perf_counter()-t:.1f}s, levels={[l[0] for l in pyr.levels]}, data={x.nbytes/1e6:.0f} MB")

    win = QQuickWindow()
    win.resize(1400, 900)
    win.setColor(QColor("white"))
    item = WaveItem(win.contentItem())
    item.setWidth(1400)
    item.setHeight(900)
    win.show()

    state = dict(t0=1500.0, span=10.0, frame=0, mode="pan", build=[], swaps=[], last=None)
    scenarios = [("pan 10 s window", "pan", 240), ("zoom 10 s -> 1 h", "zoom", 240), ("full hour view", "full", 120)]
    state["idx"] = 0
    state["left"] = scenarios[0][2]
    results = []

    def on_swap():
        now = time.perf_counter()
        if state["last"] is not None:
            state["swaps"].append((now - state["last"]) * 1e3)
        state["last"] = now

    win.frameSwapped.connect(on_swap)

    def step():
        mode = scenarios[state["idx"]][1]
        f = scenarios[state["idx"]][2] - state["left"]
        if mode == "pan":
            t0, span = 1700 + f * 0.8, 10.0
        elif mode == "zoom":
            span = 10 * (3600 / 10) ** (f / scenarios[state["idx"]][2])
            t0 = max(0, 1800 - span / 2)
        else:
            t0, span = 0.0, 3600.0
        t = time.perf_counter()
        plo, phi = pyr.envelope(t0, t0 + span, 1400)
        v = build_vertices(plo, phi, 1400, 900)
        state["build"].append((time.perf_counter() - t) * 1e3)
        item.set_vertices(v)
        state["left"] -= 1
        if state["left"] == 0:
            b, s = np.array(state["build"]), np.array(state["swaps"][3:] or [0])
            results.append((scenarios[state["idx"]][0], b.mean(), np.percentile(b, 95), np.median(s), np.percentile(s, 95), len(v)))
            img = win.grabWindow()
            ptr = img.constBits(); ptr.setsize(img.sizeInBytes())
            a = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, : img.width()]
            drawn = int((a[..., :3] < 250).any(axis=2).sum())
            results[-1] = results[-1] + (drawn,)
            img.save(f"{outdir}/qml_bench_{state['idx']}.png")
            state["build"], state["swaps"], state["last"] = [], [], None
            state["idx"] += 1
            if state["idx"] == len(scenarios):
                timer.stop()
                print(f"{'scenario':<22}{'build ms (mean/p95)':>24}{'frame ms (median/p95)':>24}{'vertices':>12}{'drawn px':>12}")
                for r in results:
                    print(f"{r[0]:<22}{r[1]:>12.1f} /{r[2]:>7.1f}{r[3]:>14.1f} /{r[4]:>7.1f}{r[5]:>12}{r[6]:>12}")
                print("renderer:", win.rendererInterface().graphicsApi())
                app.quit()
                return
            state["left"] = scenarios[state["idx"]][2]

    timer = QtCore.QTimer()
    timer.setInterval(0)
    timer.timeout.connect(step)
    QtCore.QTimer.singleShot(1000, timer.start)
    QtCore.QTimer.singleShot(120000, app.quit)
    app.exec()


if __name__ == "__main__":
    main()
