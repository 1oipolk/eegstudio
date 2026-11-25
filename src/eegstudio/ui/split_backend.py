"""Python side of the split viewer: viewports, envelope data, label geometry, and input handling.

All maths lives in ``viewer_core`` (tested without Qt); this class only wires it to QML.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PyQt6.QtCore import QObject, pyqtProperty, pyqtSignal, pyqtSlot

from ..viewer_core.envelope import MinMaxPyramid, strip_vertices
from ..viewer_core.viewmodel import TRACK_COLORS  # (one place for the colours of the label tracks)
from ..viewer_core.viewport import SplitView, Viewport, classify_wheel

TRACKS = ["doctor", "model", "final"]  # lane order, top to bottom
TRACK_NAMES = {"doctor": "医生", "model": "模型", "manual": "人工", "final": "最终"}


@dataclass
class Label:
    track: str
    start: float
    end: float | None  # None -> single-point flag
    text: str = ""
    status: str = "pending"


class SplitBackend(QObject):
    stateChanged = pyqtSignal()
    leftLabelsChanged = pyqtSignal()
    rightLabelsChanged = pyqtSignal()

    def __init__(self, left: np.ndarray, right: np.ndarray, fs: float, origin: float, labels: list[Label], names: list[str]):
        super().__init__()
        self.fs, self.origin, self.labels, self.names = fs, origin, labels, names
        self.pyr = {"left": MinMaxPyramid(left, fs), "right": MinMaxPyramid(right, fs)}
        duration = left.shape[1] / fs
        self.split = SplitView(Viewport(duration, fs), Viewport(duration, fs))
        self.items: dict = {}
        self.lanes_px = 16.0
        self.base_gain_px_per_uv = 0.0  # computed per refresh from the pane height
        self.hover_x = {"left": 0.5, "right": 0.5}  # relative pointer position, used as zoom anchor
        self._labels = {"left": [], "right": []}
        self.log: list[str] = []

    # ------------------------------------------------------------------ wiring
    def set_items(self, left_item, right_item) -> None:
        self.items = {"left": left_item, "right": right_item}
        for pane, item in self.items.items():
            item.widthChanged.connect(self.refresh)
            item.heightChanged.connect(self.refresh)
        self.refresh()

    def _vp(self, pane: str) -> Viewport:
        return self.split.left if pane == "left" else self.split.right

    @pyqtProperty(str, notify=stateChanged)
    def status(self) -> str:
        l, r = self.split.left, self.split.right
        link = " ".join(f"{k}:{'链接' if v else '独立'}" for k, v in (("时间", self.split.link["time"]), ("光标", self.split.link["cursor"]), ("幅值", self.split.link["gain"])))
        return f"左 {l.t0 + self.origin:.1f}–{l.t1 + self.origin:.1f} s    右 {r.t0 + self.origin:.1f}–{r.t1 + self.origin:.1f} s    {link}"

    @pyqtProperty("QVariantList", notify=leftLabelsChanged)
    def leftLabels(self):
        return self._labels["left"]

    @pyqtProperty("QVariantList", notify=rightLabelsChanged)
    def rightLabels(self):
        return self._labels["right"]

    # ------------------------------------------------------------------ rendering data
    def refresh(self) -> None:
        for pane, item in self.items.items():
            w, h = int(item.width()), item.height()
            if w < 8 or h < 8:
                continue
            vp = self._vp(pane)
            lo, hi = self.pyr[pane].window(vp.t0, vp.t1, w)
            ch = lo.shape[0]
            row = h / ch
            scale = row * 0.45 / 100.0 * self.split.gain[pane]  # 100 uV = 45 % of a row at gain 1
            centre = (np.arange(ch) + 0.5) * row
            item.set_vertices(strip_vertices(lo, hi, w, centre, scale), ["#286579" if pane == "left" else "#7a4e9c"])
            self._labels[pane] = self._label_geometry(pane, w)
            (self.leftLabelsChanged if pane == "left" else self.rightLabelsChanged).emit()
        self.stateChanged.emit()

    def _label_geometry(self, pane: str, width: float) -> list[dict]:
        vp, out = self._vp(pane), []
        for lab in self.labels:
            a, b = lab.start - self.origin, (lab.end if lab.end is not None else lab.start) - self.origin
            if b < vp.t0 or a > vp.t1:
                continue
            x0 = (a - vp.t0) / vp.span * width
            x1 = (b - vp.t0) / vp.span * width
            out.append(dict(track=lab.track, lane=TRACKS.index(lab.track) if lab.track in TRACKS else 0, x=x0,
                            w=max(x1 - x0, 0.0), flag=lab.end is None, color=TRACK_COLORS.get(lab.track, "#667789"),
                            text=lab.text, status=lab.status, trackName=TRACK_NAMES.get(lab.track, lab.track)))
        return out

    # ------------------------------------------------------------------ input (called from QML handlers)
    @pyqtSlot(str, float, float, float, float, bool, bool, bool, float)
    def wheel(self, pane, angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl, shift, alt, anchor_frac):
        self.log.append(f"wheel pane={pane} ady={angle_dy:.0f} adx={angle_dx:.0f} pdy={pixel_dy:.0f} pdx={pixel_dx:.0f} ctrl={ctrl} shift={shift} alt={alt}")
        act = classify_wheel(angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl=ctrl, shift=shift, alt=alt)
        if act is None:
            return
        vp = self._vp(pane)
        if act.kind == "zoom_time":
            self.split.zoom_at(pane, act.amount, vp.t0 + anchor_frac * vp.span)
        elif act.kind == "pan_time":
            self.split.pan(pane, act.amount * vp.span)
        elif act.kind == "gain":
            self.split.scale_gain(pane, act.amount)
        self.refresh()

    @pyqtSlot(str, float, float)
    def drag(self, pane, dx_px, width_px):
        if width_px > 0:
            vp = self._vp(pane)
            self.split.pan(pane, -dx_px / width_px * vp.span)
            self.refresh()

    @pyqtSlot(str, float, float)
    def pinch(self, pane, factor, anchor_frac):
        vp = self._vp(pane)
        self.split.zoom_at(pane, factor, vp.t0 + anchor_frac * vp.span)
        self.refresh()

    @pyqtSlot(str, bool)
    def setLink(self, aspect, on):
        self.split.set_link(aspect, on)
        if on and aspect == "time":
            self.split.align("left")
        self.refresh()

    def set_range(self, pane: str, a: float, b: float) -> None:
        self.split.set_range(pane, a - self.origin, b - self.origin)
        self.refresh()
