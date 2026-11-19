"""Viewport math and input mapping for the waveform viewer. Pure Python, no Qt: everything here is unit-testable.

Rules decided with the user: Ctrl+wheel zooms time (Windows precision touchpads send Ctrl+wheel for a pinch), plain wheel
scrolls vertically, Shift+wheel pans time, Alt+wheel changes amplitude. Zoom is anchored at the pointer. There is no fixed
zoom limit: the span can shrink to a few samples and grow to the whole recording.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Viewport:
    duration: float  # recording length in seconds
    fs: float
    t0: float = 0.0
    t1: float | None = None
    min_samples: int = 16  # smallest visible span, in samples

    def __post_init__(self):
        if self.duration <= 0 or self.fs <= 0:
            raise ValueError("duration and fs must be positive")
        if self.t1 is None:
            self.t1 = self.duration
        self.set_range(self.t0, self.t1)

    @property
    def span(self) -> float:
        return self.t1 - self.t0

    @property
    def min_span(self) -> float:
        return min(self.min_samples / self.fs, self.duration)

    def set_range(self, a: float, b: float) -> None:
        """Clamp to the recording and to the span limits, keeping the centre when the span has to change."""
        if not (math.isfinite(a) and math.isfinite(b)) or b <= a:
            raise ValueError("invalid range")
        span = min(max(b - a, self.min_span), self.duration)
        centre = (a + b) / 2
        a = centre - span / 2
        a = min(max(a, 0.0), self.duration - span)
        self.t0, self.t1 = a, a + span

    def zoom_at(self, factor: float, anchor: float) -> None:
        """factor > 1 zooms in. The time under ``anchor`` stays at the same relative screen position."""
        if factor <= 0 or not math.isfinite(factor):
            raise ValueError("factor must be positive")
        anchor = min(max(anchor, self.t0), self.t1)
        frac = (anchor - self.t0) / self.span
        span = min(max(self.span / factor, self.min_span), self.duration)
        a = anchor - frac * span
        a = min(max(a, 0.0), self.duration - span)
        self.t0, self.t1 = a, a + span

    def pan(self, dt: float) -> None:
        span = self.span
        a = min(max(self.t0 + dt, 0.0), self.duration - span)
        self.t0, self.t1 = a, a + span

    def pan_fraction(self, f: float) -> None:
        self.pan(f * self.span)

    def centre_on(self, t: float) -> None:
        self.pan(t - (self.t0 + self.t1) / 2)

    def fit(self) -> None:
        self.t0, self.t1 = 0.0, self.duration


@dataclass
class WheelAction:
    kind: str  # zoom_time | pan_time | scroll_vertical | gain | row_height
    amount: float  # zoom: factor (>1 = zoom in); pan: fraction of the span; scroll: pixels; gain: factor (>1 = larger)


def classify_wheel(angle_dy: float, angle_dx: float = 0.0, pixel_dy: float = 0.0, pixel_dx: float = 0.0, *, ctrl=False, shift=False,
                   alt=False) -> WheelAction | None:
    """Translate one wheel/touchpad event into a viewer action.

    ``angle_d*`` are Qt angleDelta units (120 = one notch); ``pixel_d*`` is the precise touchpad delta when available (preferred).
    Positive dy means the wheel rolled away from the user.
    """
    dy = pixel_dy if pixel_dy else angle_dy * (15.0 / 120.0)  # notches -> comparable pixel scale
    dx = pixel_dx if pixel_dx else angle_dx * (15.0 / 120.0)
    if ctrl and shift:  # Ctrl+Shift+wheel: the height of the channel rows
        d = dy or dx
        return WheelAction("row_height", math.exp(d * 0.01)) if d else None
    if ctrl:  # pinch on a precision touchpad arrives as Ctrl + wheel
        return WheelAction("zoom_time", math.exp(dy * 0.01)) if dy else None
    if alt:  # measured on Windows: with Alt held Qt delivers the wheel as horizontal (angleDelta.y = 0, angleDelta.x = +-120)
        d = dy or dx
        return WheelAction("gain", math.exp(d * 0.01)) if d else None
    if shift:  # vertical roll while Shift is held pans time (many mice turn it into horizontal already)
        d = dy or dx
        return WheelAction("pan_time", -d * 0.004) if d else None
    if dx and abs(dx) >= abs(dy):  # two-finger horizontal swipe
        return WheelAction("pan_time", -dx * 0.004)
    return WheelAction("scroll_vertical", -dy) if dy else None


@dataclass
class SplitView:
    """Two panes (e.g. raw | processed). Each linkable aspect can be switched on or off independently."""

    left: Viewport
    right: Viewport
    link: dict = field(default_factory=lambda: dict(time=True, cursor=True, gain=True))
    cursor: dict = field(default_factory=lambda: dict(left=None, right=None))
    gain: dict = field(default_factory=lambda: dict(left=1.0, right=1.0))

    def _targets(self, pane: str, aspect: str):
        other = "right" if pane == "left" else "left"
        return [pane, other] if self.link.get(aspect) else [pane]

    def _vp(self, name: str) -> Viewport:
        return self.left if name == "left" else self.right

    def zoom_at(self, pane: str, factor: float, anchor: float) -> None:
        for p in self._targets(pane, "time"):
            self._vp(p).zoom_at(factor, anchor)

    def pan(self, pane: str, dt: float) -> None:
        for p in self._targets(pane, "time"):
            self._vp(p).pan(dt)

    def set_range(self, pane: str, a: float, b: float) -> None:
        for p in self._targets(pane, "time"):
            self._vp(p).set_range(a, b)

    def set_cursor(self, pane: str, t: float) -> None:
        for p in self._targets(pane, "cursor"):
            self.cursor[p] = t

    def scale_gain(self, pane: str, factor: float) -> None:
        for p in self._targets(pane, "gain"):
            self.gain[p] = min(max(self.gain[p] * factor, 1e-3), 1e3)

    def set_link(self, aspect: str, on: bool) -> None:
        """Turning time linking on snaps the other pane to this one's range only when the caller asks (see align)."""
        if aspect not in self.link:
            raise KeyError(aspect)
        self.link[aspect] = bool(on)

    def align(self, source: str) -> None:
        """Copy the time range of ``source`` pane onto the other pane (used right after re-linking)."""
        src, dst = self._vp(source), self._vp("right" if source == "left" else "left")
        dst.set_range(src.t0, src.t1)
