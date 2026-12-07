"""The viewer's state and what it draws, without Qt. ``ViewModel.render(width, height)`` returns a ``Packet`` that the QML layer only displays.

State: which source each pane shows (raw / step snapshots / final), pane mode (single | split | overlay | diff), linked or independent
time/cursor/gain, channels (order, hidden, solo, gain), display options (auto/fixed gain, montage, band-pass/notch, bad-segment display),
quality masks, label tracks, cursor and region selection.

Two ways to get pixels (see ``source.py``): min/max envelopes from pyramids for any span, or real samples for spans up to
``MAX_SAMPLE_SPAN_S`` (needed for step snapshots, display filters and montages). When a request cannot be met the pane carries a notice
instead of a wrong picture.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

import numpy as np

from . import display_window as dw
from . import quality_view as qv
from .display import DisplayFilter, apply_montage, montage_matrix, order_channels
from .reference import NAMES as REFERENCE_NAMES
from .reference import allowed_montages, why_not
from ..pipeline.montage import pair_masks, split_pair
from .envelope import MAX_STRIP_VERTICES, MinMaxPyramid, strip_vertices
from .source import NotAvailable, SignalSource
from .viewport import SplitView, Viewport, classify_wheel
from .timeline import Timeline

MAX_SAMPLE_SPAN_S = 300.0  # the difference of two steps (made of the view's samples at once)
MAX_PIECE_SPAN_S = 1800.0  # views made of pieces (display_window.py): a stage computed on demand, a display filter, a montage
LANES = ["stim", "bad", "doctor", "model", "manual"]  # the label lanes above the traces; "bad": where any channel is masked; final events are the person's (manual) lane;
#   "stim": the electrical stimulation, a lane of its own in the sEEG branch only (there "bad" is the bad stretches without it)
LANE_OF = {"doctor": "doctor", "model": "model", "manual": "manual", "final": "manual"}
LANE_NAMES = {"stim": "电刺激", "bad": "坏道", "doctor": "医生", "model": "模型", "manual": "人工"}
START_COLOR, END_COLOR = "#d0364a", "#1f6fe0"  # the start of a seizure (red, ▶) and its end (blue, ◀) must not be mistaken for each other
TRACK_COLORS = {"doctor": "#c2701a", "model": "#9c30e8", "manual": "#2e9e5b", "final": "#1b4f9c"}  # (colours of the label tracks: orange-brown, violet, green, navy)
# How the translucent boxes are drawn over the traces (Viewer.qml has the same numbers; tests/test_colours.py keeps the two together and checks that the colours as drawn
# can be told apart: a pale tint of a hue says little, which is why the label blocks are not fainter than this).
LABEL_TINT = dict(normal=0.16, selected=0.28, muted=0.05)  # opacity of a label's block over all channels: pending, selected, rejected / covered
SELECTION_COLOR, SELECTION_TINT = "#101820", 0.22  # the box the person drags out (analysis, adding a segment, marking bad)
TRACK_NAMES = {"doctor": "医生", "model": "模型", "manual": "人工", "final": "人工（最终）"}
LAYER_COLORS = ["#286579", "#d9822b"]
CLIP_ROWS = 0.9  # a trace is cut at this fraction of its own row height, centred on the row (0.45 row each way)
MODES = ("single", "split", "overlay", "diff")
ICA_KINDS = ("ica", "ica_clean")
MIN_ROW_PX = 18.0  # rows never get thinner than this: with more channels than fit, the rows scroll (plain wheel / scroll bar / PageUp-PageDown)
MAX_THROUGH_MARKS = 60
ROW_MARGIN = 1  # rows computed beyond the edge of the plot on each side
IMPORTANT_MARKS = ("onset", "end", "start")
GLYPHS = {"start": "▶", "onset": "▶", "end": "◀"}  # an arrow tells a start from an end even in black and white


@dataclass
class LabelItem:
    track: str
    start: float
    end: float | None  # None -> a single flag
    text: str = ""
    status: str = "pending"  # pending | accepted | rejected | uncertain | covered
    id: str = ""
    kind: str = ""  # span | start | end ("" = derive from start/end)
    selected: bool = False
    badge: str = ""  # "model_auto" for a final event decided by a model
    editable: bool = False
    color: str = ""  # overrides the track colour (doctor marks: the category colour)
    category: str = ""


@dataclass
class PaneRender:
    title: str
    layers: list[dict]  # each: key, vertices (rows, n, 2), color
    rows: list[str]
    centres: list[float]
    masks: list[dict]
    labels: list[dict]
    notice: str = ""
    cursor_x: float | None = None
    selection: tuple[float, float] | None = None
    t0: float = 0.0
    t1: float = 0.0
    px_per_uv: list[float] = field(default_factory=list)
    row_h: float = 0.0
    v_offset: float = 0.0  # px the rows are scrolled up
    v_total: float = 0.0  # px of all rows together
    v_height: float = 0.0  # px of the plot area
    ticks: list[dict] = field(default_factory=list)  # ruler: f (fraction of the plot width), label, major
    bands: list[dict] = field(default_factory=list)  # records and gaps in view: f0, f1, kind, label, whole
    bad_spans: list[tuple] = field(default_factory=list)  # the "bad" lane: (x0 px, x1 px, status) where any channel is masked
    prob: list = field(default_factory=list)  # the detection probability in view: polylines of (fraction of the width, value 0..1); empty unless shown


@dataclass
class Packet:
    panes: list[PaneRender]
    overview: dict
    status: str
    needs: list[tuple[str, float, float]]  # (source key, t0, t1) that a worker should ``prepare`` before the next render
    jobs: list[tuple] = field(default_factory=list)  # (tag, function): display windows a worker should make (display_window.py); the tag says when two are the same


class ViewModel:
    def __init__(self, sources: dict[str, SignalSource], names: list[str], duration: float, *, masks_raw=None, masks_final=None, flags_final=None,
                 labels: list[LabelItem] | None = None, panes: tuple[str, str] | None = None, timeline: Timeline | None = None):
        if not sources:
            raise ValueError("need at least one source")
        for k, s in sources.items():
            missing = [] if s.reference in ("bipolar", "own") else [n for n in names if n not in s.names and n not in s.left_out]  # (a stage of electrode pairs has rows of its own; a stage may lack what the person left out)
            if missing:
                raise ValueError(f"source {k} lacks channels {missing}")
        self.sources, self.names, self.duration = sources, list(names), float(duration)
        self.masks_raw, self.masks_final, self.flags_final = masks_raw or [], masks_final or [], flags_final or []
        self.labels = labels or []
        self.timeline = timeline or Timeline.single("", "", float(duration))  # the clock of the axis; a record on its own is a timeline of one
        keys = list(sources)
        self.pane_keys = list(panes) if panes else [keys[0], keys[-1] if len(keys) > 1 else keys[0]]
        self.mode = "split" if len(keys) > 1 else "single"
        fs = max(s.fs for s in sources.values())
        self.split = SplitView(Viewport(self.duration, fs), Viewport(self.duration, fs))
        self.order_kind, self.hidden, self.solo, self.channel_gain = "file", set(), set(), {}
        # montage and display filter belong to a pane (each pane of a split view has its own); ``montage`` / ``filter`` below are the pane in use
        self.pane_montage, self.pane_filter = ["as_recorded", "as_recorded"], [DisplayFilter(), DisplayFilter()]
        self.active_pane = 0  # the pane the person last clicked: the analysis page works on it
        self._local = threading.local()  # the pane a calculation works for is the thread's own: the analysis asks for rows on a worker while the window renders
        self.gain_mode, self.bad_display = "fixed", "as_is"  # (the gain is fixed by default: 100 uV per row unit; "auto" is the "自动增益" switch under 更多)
        self.row_px: float | None = None  # None: fit all rows into the window (not thinner than MIN_ROW_PX); a number: fixed row height, the rows scroll
        self.v_offset = 0.0
        self.ica = None  # IcaModel fitted on a selection (memory only, never saved); montages "ica" (components) and "ica_clean" (components removed)
        self.ica_removed: set[int] = set()
        self.show_masks, self.show_flags = True, False
        self.cursor: float | None = None
        self.selection: tuple[float, float] | None = None
        self.tool = "browse"  # browse | annotate | analysis (explicit, so a trackpad drag cannot edit by accident)
        self.exclude_from_average: set[str] = set()
        self._amp_cache: dict[tuple, np.ndarray] = {}
        self.prob_curve = None  # ProbCurve of the automatic detection (set by the labels page), drawn in a strip under the label lanes when ``show_prob``
        self.show_prob = False
        self.prob_threshold: float | None = None  # the detection threshold: a horizontal line over the curve
        self.lanes_shown: list[str] = list(LANES)  # which label lanes are drawn (the person chooses; a hidden lane's labels are not drawn at all)
        self.lanes_allowed: tuple = tuple(l for l in LANES if l != "stim")  # the lanes this view can have (sEEG: + stim, no model lane: the branch has no detector)
        self.lane_split = False  # sEEG: the stimulation on its own lane, the bad lane only the stretches (``quality_view.lane_spans``)

    # ------------------------------------------------------------------ simple state
    @property
    def _ctx_pane(self) -> int | None:
        """The pane the calculation of THIS thread works for (set while rendering a pane, or while asking for a pane's rows); None: the pane in use."""
        return getattr(self._local, "pane", None)

    @_ctx_pane.setter
    def _ctx_pane(self, value: int | None) -> None:
        self._local.pane = value

    def _pidx(self) -> int:
        if self._ctx_pane is not None:
            return self._ctx_pane
        return self.active_pane if self.mode == "split" else 0

    # ------------------------------------------------------------------ what a pane shows: its source, the rows that source has, the montages that make sense for it
    def pane_source(self, pane: int) -> SignalSource:
        """The source a pane shows (the single, overlay and difference layouts take the first pane's)."""
        return self.sources[self.pane_keys[pane if self.mode == "split" else 0]]

    def base_names(self, src: SignalSource) -> list[str]:
        """The rows a source can supply before any montage: the viewer's electrodes (in this order), or its own rows when it is not made of those (bipolar pairs)."""
        return list(self.names) if all(n in src.names for n in self.names) else list(src.names)

    def display_rows(self, pane: int | None = None) -> list[str]:
        """The names of the rows a pane shows (after its montage): what the channel list offers to hide, solo or scale."""
        saved = self._ctx_pane
        self._ctx_pane = self._pidx() if pane is None else pane
        try:
            return list(self._rows()[0])
        finally:
            self._ctx_pane = saved

    def available_montages(self, pane: int | None = None) -> tuple[str, ...]:
        """The montages that make sense for what the pane shows (reference.py)."""
        return allowed_montages(self.pane_source(self._pidx() if pane is None else pane).reference)

    def effective_montage(self, pane: int | None = None) -> str:
        """The montage in force for a pane: the one chosen, unless the pane's signal is in a reference where it makes no sense (then the rows as they are)."""
        p = self._pidx() if pane is None else pane
        want = self.pane_montage[p]
        return want if want in self.available_montages(p) else "as_recorded"

    @property
    def montage(self) -> str:
        return self.pane_montage[self._pidx()]

    @montage.setter
    def montage(self, v: str) -> None:
        self.pane_montage[self._pidx()] = v

    @property
    def filter(self) -> DisplayFilter:
        return self.pane_filter[self._pidx()]

    @filter.setter
    def filter(self, f: DisplayFilter) -> None:
        self.pane_filter[self._pidx()] = f

    def set_active_pane(self, pane: int) -> None:
        if pane not in (0, 1):
            raise ValueError(pane)
        self.active_pane = pane

    def set_pane_montage(self, pane: int, kind: str) -> None:
        self._ctx_pane = pane
        try:
            self.set_montage(kind)
        finally:
            self._ctx_pane = None

    def set_pane_filter(self, pane: int, **kw) -> None:
        self._ctx_pane = pane
        try:
            self.set_filter(**kw)
        finally:
            self._ctx_pane = None

    def vp(self, pane: int) -> Viewport:
        return self.split.left if pane == 0 else self.split.right

    def set_step(self, pane: int, key: str) -> str:
        if key not in self.sources:
            raise KeyError(key)
        self.pane_keys[pane] = key
        return self._fix_montages()

    def _fix_montages(self) -> str:
        """After another stage is shown: a montage that makes no sense for it (average of an average-referenced signal, pairs of pairs) goes back to the rows as they are;
        returns what was said to the person ("" when nothing changed)."""
        said = []
        for p in (0, 1):
            src = self.sources[self.pane_keys[p]]
            if self.pane_montage[p] not in allowed_montages(src.reference):
                said.append(f"{'左' if p == 0 else '右'}窗：" + why_not(src.reference, self.pane_montage[p]) + "，已改回原样")
                self.pane_montage[p] = "as_recorded"
        return "；".join(said)

    def inherit_view(self, other: "ViewModel") -> None:
        """Take over where another state of the same record was looking (window, panes, layout, gain, rows), as far as this one has the same things:
        the working preview is rebuilt whenever a parameter changes and must not throw the person back to the start of the record."""
        if abs(other.duration - self.duration) < 1e-6:
            for mine, theirs in ((self.split.left, other.split.left), (self.split.right, other.split.right)):
                mine.set_range(theirs.t0, theirs.t1)
            self.split.link, self.split.cursor, self.split.gain = dict(other.split.link), dict(other.split.cursor), dict(other.split.gain)
            self.cursor, self.selection = other.cursor, other.selection
        if all(k in self.sources for k in other.pane_keys):
            self.pane_keys = list(other.pane_keys)
        self.mode = other.mode if other.mode != "overlay" or len(self.sources) > 1 else self.mode
        self.row_px, self.v_offset = other.row_px, other.v_offset
        self.gain_mode, self.channel_gain = other.gain_mode, dict(other.channel_gain)
        self.pane_montage, self.pane_filter = list(other.pane_montage), list(other.pane_filter)
        self.active_pane = other.active_pane
        self.order_kind, self.hidden, self.solo = other.order_kind, set(other.hidden), set(other.solo)
        self.show_masks, self.show_flags = other.show_masks, other.show_flags
        self.show_prob = other.show_prob
        self.lanes_shown = list(other.lanes_shown)

    def clock_summary(self) -> str:
        """Time of day of the window and of the cursor (and the record and the time inside it), for the status line."""
        tl, vp = self.timeline, self.vp(0)
        a, b = tl.clock_text(vp.t0), tl.clock_text(vp.t1)
        text = f"时间 {a} → {b[11:] if a[:10] == b[:10] else b}" if len(a) > 10 and len(b) > 10 else f"时间 {a} → {b}"
        if self.cursor is not None:
            rec = tl.record_text(self.cursor)
            text += f"    光标 {tl.clock_text(self.cursor)}" + (f"（{rec}）" if rec and len(tl.segments) > 1 else f"（记录内 {rec.split(' ', 1)[-1]}）" if rec else "")
        return text

    def jump_clock(self, text: str, span: float | None = None) -> bool:
        """Centre both panes on a time of day typed by the person; False when no record covers it."""
        t = self.timeline.find_clock(text)
        if t is None:
            return False
        self.jump_to(t, span=span)
        self.cursor = t
        return True

    def jump_record(self, direction: int) -> bool:
        """Start of the next / previous record on the timeline (from the centre of the window)."""
        vp = self.vp(0)
        seg = self.timeline.step_record((vp.t0 + vp.t1) / 2, direction)
        if seg is None:
            return False
        self.jump_to(seg.offset + min(vp.span, seg.duration) / 2, span=min(vp.span, seg.duration))
        return True

    def compare_with_previous(self, key: str, order: list[str]) -> None:
        """A = the step before ``key`` in ``order``, B = ``key`` (the "对比上一步" button)."""
        i = order.index(key)
        if i == 0:
            raise ValueError("the first step has no previous step")
        self.pane_keys = [order[i - 1], key]
        self.mode = "split"

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode

    def set_order(self, kind: str) -> None:
        order_channels(self.names, kind)
        self.order_kind = kind

    def toggle_hidden(self, name: str) -> None:
        self.hidden ^= {name}

    def toggle_solo(self, name: str) -> None:
        self.solo ^= {name}

    def set_channel_gain(self, name: str, factor: float) -> None:
        if not (np.isfinite(factor) and 0.05 <= factor <= 50):
            raise ValueError("channel gain must be between 0.05 and 50")
        self.channel_gain[name] = factor

    def set_montage(self, kind: str) -> None:
        src = self.pane_source(self._pidx())
        why = why_not(src.reference, kind) if kind in ("as_recorded", "average", "bipolar", "ica", "ica_clean") else ""
        if why:
            raise ValueError(why)
        base = self.base_names(src)
        if kind in ICA_KINDS:
            if self.ica is None:
                raise ValueError("还没有 ICA：先在“分析”页对一段数据做 ICA")
            if list(self.ica.names) != base:
                raise ValueError("这个 ICA 是对另一组通道做的（这个窗格的行不同）：在这个窗格的信号上重新做一次")
        else:
            montage_matrix(kind, base, tuple(self.exclude_from_average))  # validates
        self.montage = kind

    def set_ica(self, model) -> None:
        """Keep a fitted model (or None); a montage that depends on a model that is gone falls back to the recorded channels."""
        self.ica = model
        self.ica_removed = set()
        if model is None:
            self.pane_montage = ["as_recorded" if m in ICA_KINDS else m for m in self.pane_montage]

    def toggle_ica_component(self, k: int) -> None:
        if self.ica is None or not 0 <= k < self.ica.k:
            raise ValueError("no such component")
        self.ica_removed ^= {k}

    def set_filter(self, **kw) -> None:
        f = DisplayFilter(**kw)
        for s in self.sources.values():
            f.validate(s.fs)
        self.filter = f

    def set_bad_display(self, mode: str) -> None:
        if mode not in ("as_is", "zero", "hide"):
            raise ValueError(mode)
        self.bad_display = mode

    def set_cursor(self, t: float | None) -> None:
        self.cursor = None if t is None else min(max(t, 0.0), self.duration)

    def set_selection(self, a: float | None, b: float | None = None) -> None:
        self.selection = None if a is None else (min(a, b), max(a, b))

    def jump_to(self, t: float, span: float | None = None) -> None:
        """Centre both (linked) panes on ``t`` (a bad-channel list entry, a label, the next event...), optionally with a new span."""
        for p in (0, 1):
            vp = self.vp(p)
            if span:
                vp.set_range(t - span / 2, t + span / 2)
            else:
                vp.centre_on(t)

    def next_bad(self, direction: int, channel: str | None = None) -> float | None:
        """Start of the next/previous hard mask after/before the current view centre (optionally for one channel); None if there is none."""
        centre = (self.vp(0).t0 + self.vp(0).t1) / 2
        rows = [r for r in qv.bad_list(self.masks_raw, statuses=("invalid",)) if channel is None or r["channel"] == channel]
        if direction > 0:
            c = [r["start"] for r in rows if r["start"] > centre + 1e-6]
            return min(c) if c else None
        c = [r["start"] for r in rows if r["start"] < centre - 1e-6]
        return max(c) if c else None

    # ------------------------------------------------------------------ input
    def wheel(self, pane: int, angle_dy=0.0, angle_dx=0.0, pixel_dy=0.0, pixel_dx=0.0, *, ctrl=False, shift=False, alt=False, anchor_frac=0.5):
        act = classify_wheel(angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl=ctrl, shift=shift, alt=alt)
        if act is None:
            return None
        vp = self.vp(pane)
        if act.kind == "zoom_time":
            self.split.zoom_at("left" if pane == 0 else "right", act.amount, vp.t0 + anchor_frac * vp.span)
        elif act.kind == "pan_time":
            self.split.pan("left" if pane == 0 else "right", act.amount * vp.span)
        elif act.kind == "gain":
            self.split.scale_gain("left" if pane == 0 else "right", act.amount)
        elif act.kind == "scroll_vertical":
            self.scroll_rows(act.amount * 3.0)
        elif act.kind == "row_height":
            self.resize_rows(act.amount)
        return act.kind

    def resize_rows(self, factor: float) -> None:
        """Make the rows taller (>1) or thinner (<1), starting from the height they have now (fit mode becomes a fixed height)."""
        base = self.row_px or getattr(self, "_row_h", 30.0)
        self.row_px = min(max(base * float(factor), MIN_ROW_PX), 400.0)

    def set_row_height(self, px: float | None) -> None:
        if px is not None and not (MIN_ROW_PX <= px <= 400):
            raise ValueError(f"row height must be between {MIN_ROW_PX:g} and 400 px")
        self.row_px = px
        self.v_offset = 0.0 if px is None else self.v_offset

    def scroll_rows(self, dpx: float) -> None:
        self.v_offset = max(0.0, self.v_offset + dpx)  # clamped to the real range at the next render

    def set_v_fraction(self, f: float) -> None:
        """Scroll bar: 0 = top, 1 = bottom."""
        self.v_offset = max(0.0, min(float(f), 1.0)) * self._v_range

    _v_range = 0.0

    # ------------------------------------------------------------------ helpers
    def _rows(self) -> tuple[list[str], np.ndarray | None]:
        """Displayed channel names (after the montage) and the montage matrix (None when as recorded)."""
        base = self.base_names(self.pane_source(self._pidx()))
        kind = self.effective_montage()
        if kind == "as_recorded":
            return base, None
        if kind in ICA_KINDS:
            if self.ica is None or list(self.ica.names) != base:
                return base, None
            if kind == "ica":
                return self.ica.component_names, self.ica.display_unmix()
            return base, self.ica.clean_matrix(self.ica_removed)
        out, m = montage_matrix(kind, base, tuple(self.exclude_from_average))
        return out, m

    def _visible(self, display_names: list[str]) -> list[int]:
        order = order_channels(display_names, "clinical" if self.order_kind == "clinical" else "file")
        idx = [i for i in order if display_names[i] not in self.hidden and (not self.solo or display_names[i] in self.solo)]
        return idx

    def _amp_reference(self, display_names: list[str], matrix, src: SignalSource | None = None) -> np.ndarray:
        src = src or self.pane_source(self._pidx())
        kind = self.effective_montage()
        if self.gain_mode == "fixed":
            return np.full(len(display_names), 100.0, np.float32)
        if kind == "ica":  # components are in arbitrary units (10 uV per SD): a fixed reference
            return np.full(len(display_names), 25.0, np.float32)
        base = self.base_names(src)
        key = (kind, tuple(base), tuple(display_names))
        if key not in self._amp_cache:
            ref = None
            for s in [src] + [x for x in self.sources.values() if x is not src]:  # (the same scale for every stage that has these rows)
                if self.base_names(s) != base:
                    continue
                try:
                    amp = s.robust_amplitude()
                    ref = np.array([amp[s.names.index(n)] for n in base], np.float32)
                    break
                except NotAvailable:
                    continue
            if ref is None:
                ref = self._pair_amplitude(base)
            out = ref if matrix is None else (np.abs(matrix) @ ref)
            self._amp_cache[key] = np.maximum(out, 1.0).astype(np.float32)
        return self._amp_cache[key]

    def _pair_amplitude(self, base: list[str]) -> np.ndarray:
        """The reference amplitude of rows that are pairs "A-B" when the source cannot say: from the electrodes' (the two amplitudes added, as for any montage row);
        100 uV where nothing is known."""
        out = np.full(len(base), 100.0, np.float32)
        electrodes = {}
        for s in self.sources.values():
            if all(n in s.names for n in self.names):
                try:
                    amp = s.robust_amplitude()
                    electrodes = {n: float(amp[s.names.index(n)]) for n in self.names}
                    break
                except NotAvailable:
                    continue
        for i, n in enumerate(base):
            a, _, b = n.partition("-")
            if a in electrodes and b in electrodes:
                out[i] = electrodes[a] + electrodes[b]
        return out

    def _src_rows(self, src: SignalSource, names) -> list[int]:
        """The rows of ``src`` that hold ``names`` (``src.names.index`` for each, from a map made once per source and list of names: the view asks at every frame)."""
        cache = self.__dict__.setdefault("_src_rows_cache", {})
        key = (id(src), tuple(names))
        got = cache.get(key)
        if got is None or got[0] is not src:
            if len(cache) > 32:
                cache.clear()
            at = {n: i for i, n in reversed(list(enumerate(src.names)))}  # (the first one of a name, as list.index finds it)
            missing = [n for n in names if n not in at]
            if missing:
                raise ValueError(f"{missing[0]!r} is not in list")
            got = cache[key] = (src, [at[n] for n in names])
        return got[1]

    def _display_baseline(self, src: SignalSource, display_names: list[str], matrix) -> np.ndarray:
        """Per-row offset (uV) removed for display only: the source's own baseline in the montage; none when a high-pass already removed the DC."""
        if self.filter.highpass:
            return np.zeros(len(display_names), np.float32)
        base = np.asarray(src.baseline(), np.float32)[self._src_rows(src, self.base_names(src))]
        return base if matrix is None else (matrix @ base).astype(np.float32)

    def _needs_samples(self) -> bool:
        return self.effective_montage() != "as_recorded" or self.filter.active

    def _margin_span(self, t0: float, t1: float) -> tuple[float, float]:
        """The span actually loaded for [t0, t1): a margin on each side when a display filter needs context (zero-phase edge effects)."""
        margin = min(10.0, t1 - t0) if self.filter.active else 0.0
        return t0 - margin, t1 + margin

    def _samples_for(self, src: SignalSource, t0: float, t1: float, matrix, rows=None) -> np.ndarray:
        """Real samples of [t0, t1) in display rows: loaded with a margin, filtered, re-montaged, cropped. ``rows`` (display rows, only without a montage): just these
        rows; every step works row by row, so each row is the same as in the whole set."""
        a, b = self._margin_span(t0, t1)
        idx = self._src_rows(src, self.base_names(src))
        if rows is not None and matrix is None:
            x = src.window(a, b, [idx[i] for i in rows])
        else:
            x = src.window(a, b)[idx]
        if self.filter.active:
            x = self.filter.apply(x, src.fs)
        if matrix is not None:
            x = apply_montage(x, matrix)
            if rows is not None:
                x = x[list(rows)]
        i0 = int(round((t0 - a) * src.fs))
        return x[:, i0:i0 + int(round((t1 - t0) * src.fs))]

    def _layer_envelope(self, src: SignalSource, t0, t1, px, matrix, sample_path: bool, rows=None):
        """(min, max) per column of the display rows ``rows`` (None: all), in that order."""
        if rows is not None and len(rows) == 0:  # (no row on screen: nothing to read)
            return np.zeros((0, px), np.float32), np.zeros((0, px), np.float32)
        if sample_path:
            arr = self._samples_for(src, t0, t1, matrix, rows)
            return MinMaxPyramid(arr, src.fs).window(0.0, arr.shape[1] / src.fs, px)
        idx = self._src_rows(src, self.base_names(src))
        lo, hi = src.envelope(t0, t1, px, idx if rows is None else [idx[i] for i in rows])
        return lo, hi

    def _window_envelope(self, src: SignalSource, t0, t1, px, matrix, rows, jobs: list):
        """(min, max) of the display rows ``rows`` from the source's pieces (display_window.py). A piece that is missing is made at once when the view's missing pieces
        are few samples of stored data (19 EEG channels: as before), else by the worker (``jobs``, nearest the view first, then the ones just around it); meanwhile its
        span is drawn from a piece kept at another zoom or from the stage's stored envelope. None when nothing at all is there yet."""
        base = self.base_names(src)
        idx = list(self._src_rows(src, base))
        filt = self.filter
        spec = dw.spec_of(src, filt, matrix, base)
        store = self.__dict__.get("_store")
        if store is None:
            store = self.__dict__["_store"] = dw.Store()
        block, length, view, around = dw.plan(src, t0, t1, px)
        mcopy = None if matrix is None else matrix.copy()
        dur = float(src.duration)

        def maker(k):
            def make():
                if store.get((spec, block, k)) is None:
                    store.put(dw.build(src, idx, filt, mcopy, k, block, spec))
            return make

        def mine(k):
            got = store.get((spec, block, k))
            return got if got is not None and got.src is src else None

        have = {k: mine(k) for k in view}
        missing = [k for k, v in have.items() if v is None]
        if missing and getattr(src, "cheap", True):
            fm = dw.FILTER_MARGIN_S if filt.active else 0.0
            if len(idx) * sum(length + 2 * fm for _ in missing) * src.fs <= dw.SYNC_SAMPLES:
                for k in missing:
                    maker(k)()
                    have[k] = mine(k)
                missing = [k for k, v in have.items() if v is None]
        pieces = [(v.a, v.b, (lambda a, b, n, v=v: v.envelope(a, b, n, rows))) for v in have.values() if v is not None]
        uncovered = False
        if missing:
            others = store.of_spec(spec)
            for k in missing:
                a, b = dw.span_of(k, length, dur)
                alt = self._other_pieces(others, block, a, b, src)
                if alt:
                    pieces += [(max(v.a, a), min(v.b, b), (lambda x, y, n, v=v: v.envelope(x, y, n, rows))) for v in alt]
                elif src.stage_covers(a, b):
                    pieces.append((a, b, (lambda x, y, n: src.stage_envelope(x, y, n, rows))))
                else:
                    uncovered = True
                jobs.append(((spec, block, k), maker(k)))
        for k in around:
            if mine(k) is None:
                jobs.append(((spec, block, k), maker(k)))
        if not pieces:
            return None
        if uncovered:
            self._partial = True
        return dw.compose(t0, t1, px, len(rows), pieces)

    @staticmethod
    def _other_pieces(others: dict, block: int, a: float, b: float, src) -> list:
        """Pieces kept at another zoom that together cover [a, b): the finest such zoom first (a coarser one is never wrong, only less sharp)."""
        for blk in sorted(others):
            if blk == block:
                continue
            length = dw.piece_len(blk)
            ks = range(int(math.floor(a / length)), int(math.floor((b - 1e-9) / length)) + 1)
            got = [others[blk].get(k) for k in ks]
            if got and all(v is not None and v.src is src for v in got):
                return got
        return []

    def _apply_bad_display(self, lo, hi, rect_masks, px, px_per_uv_rows, display_rows):
        """``display_rows[m["row"]]``: the row of ``lo``/``hi`` that a mask's row (its place among the rows shown) is drawn in; -1: not drawn (off screen)."""
        if self.bad_display == "as_is" or not rect_masks:
            return lo, hi
        lo, hi = lo.copy(), hi.copy()
        for m in rect_masks:
            if m["status"] not in qv.DRAWN_HARD or m["row"] >= len(display_rows) or display_rows[m["row"]] < 0:
                continue
            r = display_rows[m["row"]]
            c0, c1 = int(np.floor(m["x0"] * px)), int(np.ceil(m["x1"] * px))
            if self.bad_display == "hide":
                lo[r, c0:c1] = np.nan
                hi[r, c0:c1] = np.nan
            else:  # zero: a thin baseline instead of the signal
                e = 0.6 / max(px_per_uv_rows[r], 1e-9)
                lo[r, c0:c1], hi[r, c0:c1] = -e, e
        return lo, hi

    def _mask_table(self, masks: list[dict]) -> "qv.MaskTable":
        cache = getattr(self, "_mask_tables", None)
        if cache is None or cache[0] is not masks or cache[1].n != len(masks):  # (the list itself, not its id: an id can be reused by another list)
            cache = self._mask_tables = (masks, qv.MaskTable(masks))
        return cache[1]

    def _row_masks(self, masks: list[dict], names: list[str]) -> list[dict]:
        """The masks as the rows have them: a pair row ("Fp1-F3": a bipolar stage, or the bipolar montage) is masked wherever either electrode is. One list per (masks, rows),
        so the caches downstream (which compare the list itself) keep working."""
        if not masks or not any(split_pair(n) for n in names):
            return masks
        cache = self.__dict__.setdefault("_pair_mask_cache", {})
        key = (id(masks), tuple(names))
        c = cache.get(key)
        if c is None or c[0] is not masks or c[1] != len(masks):
            if len(cache) > 6:
                cache.clear()
            c = cache[key] = (masks, len(masks), pair_masks(masks, names))
        return c[2]

    raw_mask_keys = ("S0", "S1")  # the stages that show the first masks (``masks_raw``): EEG's raw signal and its quality masks; the sEEG branch's steps set their own

    def _mask_source(self, key: str):
        if key in self.raw_mask_keys or not self.masks_final:
            return self.masks_raw
        if not self.show_flags:
            return self.masks_final
        c = getattr(self, "_with_flags", None)  # one list per (masks, flags): the caches downstream compare lists, a fresh concatenation at every frame would defeat them
        if c is None or c[0] is not self.masks_final or c[1] is not self.flags_final:
            c = self._with_flags = (self.masks_final, self.flags_final, self.masks_final + self.flags_final)
        return c[2]

    def set_lanes(self, lanes) -> None:
        self.lanes_shown = [l for l in LANES if l in set(lanes)]

    @property
    def lanes_drawn(self) -> list[str]:
        """The lanes shown that this view can have (top to bottom)."""
        return [l for l in self.lanes_shown if l in self.lanes_allowed]

    def lane_of(self, track: str) -> int:
        """Row of a track's lane among the lanes drawn (-1: hidden)."""
        name = LANE_OF.get(track, track)
        drawn = self.lanes_drawn
        return drawn.index(name) if name in drawn else -1

    def _bad_spans(self, masks: list[dict], vp: Viewport, width: float) -> list[tuple]:
        """Pixel spans of the "bad" lane: where at least one channel is masked (invalid / unknown), merged across channels, and, in the suspect colour, where the
        common-mode flag stands (many channels with a huge excursion at once: it masks nothing, so it would not show otherwise); computed once per list."""
        if self.lane_split:
            return self._split_spans(masks, vp, width) if ("bad" in self.lanes_drawn or "stim" in self.lanes_drawn) else []
        if "bad" not in self.lanes_drawn:
            return []
        return self._hard_spans(masks, vp, width) + self._common_mode_spans(vp, width)

    def _split_spans(self, masks: list[dict], vp: Viewport, width: float) -> list[tuple]:
        cache = self.__dict__.setdefault("_split_cache", {})
        c = cache.get(id(masks))
        if c is None or c[0] is not masks or c[1] != len(masks):
            if len(cache) > 6:
                cache.clear()
            c = cache[id(masks)] = (masks, len(masks), qv.lane_spans(masks))
        sx = width / vp.span
        return [(float((max(a, vp.t0) - vp.t0) * sx), float((min(b, vp.t1) - vp.t0) * sx), st) for a, b, st in c[2] if b > vp.t0 and a < vp.t1]

    def _common_mode_spans(self, vp: Viewport, width: float) -> list[tuple]:
        flags = self.flags_final
        if not flags:
            return []
        c = getattr(self, "_cm_cache", None)
        if c is None or c[0] is not flags or c[1] != len(flags):
            spans = qv.union_spans([f for f in flags if "common_mode" in f.get("reason", "") or "clip_episode" in f.get("reason", "")], ("suspect",))
            c = self._cm_cache = (flags, len(flags), spans)
        sx = width / vp.span
        return [(float((max(a, vp.t0) - vp.t0) * sx), float((min(b, vp.t1) - vp.t0) * sx), st) for a, b, st in c[2] if b > vp.t0 and a < vp.t1]

    def _hard_spans(self, masks: list[dict], vp: Viewport, width: float) -> list[tuple]:
        if not masks:
            return []
        cache = self.__dict__.setdefault("_union_cache", {})  # one entry per mask list: the two panes of a split view show different ones (S1 | final)
        c = cache.get(id(masks))
        if c is None or c[0] is not masks or c[1] != len(masks):
            if len(cache) > 6:
                cache.clear()
            spans = qv.union_spans(masks)
            c = cache[id(masks)] = (masks, len(masks), np.array([a for a, _, _ in spans]), np.array([b for _, b, _ in spans]), [st for _, _, st in spans])
        a, b, st = c[2], c[3], c[4]
        if len(a) == 0:
            return []
        keep = np.flatnonzero((b > vp.t0) & (a < vp.t1))
        sx = width / vp.span
        return [(float((max(a[i], vp.t0) - vp.t0) * sx), float((min(b[i], vp.t1) - vp.t0) * sx), st[i]) for i in keep]

    def _label_geometry(self, vp: Viewport, width: float) -> list[dict]:
        out = []
        for lab in self.labels:
            a, b = lab.start, lab.end if lab.end is not None else lab.start
            if b < vp.t0 or a > vp.t1:
                continue
            lane = self.lane_of(lab.track)
            if lane < 0:  # its lane is switched off: not drawn
                continue
            x0, x1 = (a - vp.t0) / vp.span * width, (b - vp.t0) / vp.span * width
            out.append(dict(id=lab.id, track=lab.track, lane=lane, x=x0, w=max(x1 - x0, 0.0), flag=lab.end is None,
                            color=lab.color or TRACK_COLORS.get(lab.track, "#667789"), text=lab.text, status=lab.status, trackName=TRACK_NAMES.get(lab.track, lab.track),
                            kind=lab.kind or ("span" if lab.end is not None else "start"), glyph=GLYPHS.get(lab.kind or ("" if lab.end is not None else "start"), "") or GLYPHS.get(lab.category, ""), selected=lab.selected, badge=lab.badge, editable=lab.editable, start=lab.start,
                            end=lab.end if lab.end is not None else lab.start, category=lab.category, room=width))
        # doctor marks are thin lines: their text may only use the room up to the next mark of that lane
        marks = sorted((o for o in out if o["track"] == "doctor"), key=lambda o: o["x"])
        for cur, nxt in zip(marks, marks[1:] + [None]):
            cur["room"] = (nxt["x"] if nxt else width) - cur["x"]
        dense = len(marks) > MAX_THROUGH_MARKS  # a forest of lines through the waveform hides the waveform: then only the important marks cross it (all stay in the lane)
        for o in out:
            o["through"] = not (dense and o["track"] == "doctor" and o["category"] not in IMPORTANT_MARKS and not o["selected"])
        return out

    # ------------------------------------------------------------------ rendering
    def _name(self, key: str) -> str:
        return f"{key} {self.sources[key].label}"

    def _pane_specs(self) -> list[tuple[str, list[str]]]:
        a, b = self.pane_keys
        if self.mode == "single":
            return [(self._name(a), [a])]
        if self.mode == "overlay":
            return [(f"{self._name(a)}  +  {self._name(b)}", [a, b])]
        if self.mode == "diff":
            return [(self._name(a), [a]), (f"差值：{self._name(a)} − {self._name(b)}", ["diff"])]
        return [(self._name(a), [a]), (self._name(b), [b])]

    def _decide_path(self, srcs: list[SignalSource], diff: bool, t0: float, t1: float) -> tuple[bool, str]:
        """(use real samples?, notice). Step snapshots and differences need samples; filters and montages need them too but can fall
        back to the plain envelope with a notice when the span is too long."""
        must = diff or any(not s.pyramid_for(t0, t1) for s in srcs)
        want = must or self._needs_samples()
        if not want:
            return False, ""
        limit = MAX_SAMPLE_SPAN_S if diff else MAX_PIECE_SPAN_S  # (the difference is made of the view's samples at once; the others in pieces)
        if (t1 - t0) <= limit:
            return True, ""
        if must:
            return False, f"放大到 {limit / 60:.0f} 分钟以内才能显示此视图（当前 {(t1 - t0) / 60:.1f} 分钟）"
        return False, f"显示滤波/导联组合只在 ≤{limit / 60:.0f} 分钟的范围内可用；当前显示未滤波的原始包络"

    def render(self, width: int, height: float) -> Packet:
        try:
            return self._render(width, height)
        finally:
            self._ctx_pane = None

    def _render(self, width: int, height: float) -> Packet:
        specs = self._pane_specs()
        # each pane has its own montage (rows) and filter; the difference view takes the first pane's. Panes share the row height and the scroll.
        n_rows = 1
        for p, (_title, keys) in enumerate(specs):
            self._ctx_pane = 0 if "diff" in keys else p
            n_rows = max(n_rows, len(self._visible(self._rows()[0])))
        row_h = self.row_px if self.row_px else max(height / n_rows, MIN_ROW_PX)
        total = row_h * n_rows
        self._v_range = max(0.0, total - height)
        self.v_offset = min(max(self.v_offset, 0.0), self._v_range)
        self._row_h = row_h
        px = max(int(width), 1)
        panes, needs, jobs = [], [], []
        for p, (title, keys) in enumerate(specs):
            self._ctx_pane = 0 if "diff" in keys else p
            names, matrix = self._rows()
            vis = self._visible(names)
            centres = [(k + 0.5) * row_h - self.v_offset for k in range(len(vis))]
            # only the rows on screen are computed and drawn (a trace never leaves its own row: CLIP_ROWS); 198 contacts at 18 px are 3500 px, the plot shows 40-50 of them
            k0 = max(0, int(math.floor(self.v_offset / row_h)) - ROW_MARGIN)
            k1 = min(len(vis), int(math.ceil((self.v_offset + height) / row_h)) + ROW_MARGIN)
            on = list(range(k0, max(k0, k1)))
            drawn = [vis[k] for k in on]
            ref = self._amp_reference(names, matrix, self.pane_source(p))
            vp = self.vp(p)
            t0, t1 = vp.t0, vp.t1
            diff = "diff" in keys
            srcs = [self.sources[self.pane_keys[0]], self.sources[self.pane_keys[1]]] if diff else [self.sources[k] for k in keys]
            use_samples, notice = self._decide_path(srcs, diff, t0, t1)
            mixed = len({tuple(self.base_names(s)) for s in srcs}) > 1  # two stages whose rows differ (electrodes | pairs) cannot be laid over or subtracted
            if mixed:
                notice = "这两个阶段的通道不同（电极 / 电极对）：不能叠加或相减，请用左右分屏分别看"
            if not notice and not srcs[0].has_data(t0, t1) and any(sg.end > t0 and sg.offset < t1 for sg in self.timeline.segments):
                # a view over records that have no result of this stage (not processed yet, or the result is in another reference than the other records')
                notice = f"{srcs[0].label}：这段时间的记录还没有这个阶段的结果（没处理，或结果的参考与其他记录不同，需要重新运行）"
            layers, rect_masks = [], []
            bad_spans = self._bad_spans(self._mask_source(srcs[0].key), vp, width)
            if not mixed and not (notice and (diff or any(not s.pyramid_for(t0, t1) for s in srcs))):
                key0 = srcs[0].key
                masks = self._row_masks(self._mask_source(key0), names) if self.show_masks else []
                rect_masks = self._mask_table(masks).rects([names[i] for i in vis], t0, t1, width) if masks else []
                try:
                    if use_samples and diff:  # (the difference of two steps: their samples of the view itself, prepared by the worker first)
                        a, b = self._margin_span(t0, t1)
                        pending = [s for s in srcs if not s.ready(a, b, True)]
                        for s in pending:
                            needs.append((s.key, a, b))
                        if pending:
                            raise _Pending
                    if diff:
                        sa, sb = srcs
                        if sa.fs != sb.fs:
                            notice = "两个步骤的采样率不同，无法逐点相减（请比较同一采样率的相邻步骤）"
                        else:
                            d = self._samples_for(sa, t0, t1, matrix, drawn) - self._samples_for(sb, t0, t1, matrix, drawn)
                            lo, hi = MinMaxPyramid(d, sa.fs).window(0.0, d.shape[1] / sa.fs, px)
                            mid = np.nanmedian((lo + hi) / 2, axis=1)  # a difference of two steps carries the removed DC: centre it
                            layers.append(self._layer(lo, hi, drawn, on, len(vis), width, ref, p, "diff", LAYER_COLORS[0], centres, rect_masks, names, mid))
                    else:
                        self._partial = False
                        got = [self._window_envelope(s, t0, t1, px, matrix, drawn, jobs) if use_samples else self._layer_envelope(s, t0, t1, px, matrix, False, drawn)
                               for s in srcs]  # (every source asks for its window before any waits: one round of work for both layers)
                        if any(g is None for g in got):
                            raise _Pending
                        if self.__dict__.pop("_partial", False):
                            notice = "正在计算…"
                        for li, (s, (lo, hi)) in enumerate(zip(srcs, got)):
                            base = self._display_baseline(s, names, matrix)
                            layers.append(self._layer(lo, hi, drawn, on, len(vis), width, ref, p, s.key, LAYER_COLORS[li % 2], centres, rect_masks if li == 0 else [], names,
                                                      base[drawn]))
                except _Pending:
                    notice, layers = "正在计算…", []
                except NotAvailable as e:
                    notice, layers = str(e), []
            cursor_x = None if self.cursor is None or not (t0 <= self.cursor <= t1) else (self.cursor - t0) / (t1 - t0) * width
            sel = None
            if self.selection and self.selection[1] > t0 and self.selection[0] < t1:
                sel = ((max(self.selection[0], t0) - t0) / (t1 - t0) * width, (min(self.selection[1], t1) - t0) / (t1 - t0) * width)
            gain = self.split.gain["left" if p == 0 else "right"]
            pxv = [float(row_h * 0.45 / ref[i] * gain * self.channel_gain.get(names[i], 1.0)) for i in vis]
            span = t1 - t0
            ticks = [dict(f=(k["t"] - t0) / span, label=k["label"], major=k["major"]) for k in self.timeline.ticks(t0, t1, target=max(3, int(width / 100)), px=width)]
            bands = [dict(f0=(b["t0"] - t0) / span, f1=(b["t1"] - t0) / span, kind=b["kind"], label=b["label"], whole=b["whole"]) for b in self.timeline.bands(t0, t1)]
            prob = self.prob_curve.window(t0, t1, px) if self.show_prob and self.prob_curve else []
            panes.append(PaneRender(title, layers, [names[i] for i in vis], centres, rect_masks, self._label_geometry(vp, width), notice, cursor_x, sel, t0, t1, pxv,
                                    row_h, self.v_offset, total, float(height), ticks, bands, bad_spans, prob))
        return Packet(panes, self._overview(), self._status(), needs, jobs)


    def _layer(self, lo_v, hi_v, drawn, on, n_shown, width, ref, pane, key, color, centres, rect_masks, names, baseline=None):
        """The vertices of the rows drawn: ``lo_v``/``hi_v`` and ``baseline`` are those rows' (display rows ``drawn``, at the places ``on`` among the ``n_shown`` rows
        shown). The layer's ``rows`` says for every vertex row its place among the rows shown (``PaneRender.rows``)."""
        row_h = self._row_h
        gain = self.split.gain["left" if pane == 0 else "right"]
        px_per_uv = np.array([row_h * 0.45 / ref[i] * gain * self.channel_gain.get(names[i], 1.0) for i in drawn], np.float32)
        if baseline is not None:
            b = np.asarray(baseline, np.float32)[:, None]
            lo_v, hi_v = lo_v - b, hi_v - b
        where = np.full(n_shown, -1, np.int64)
        where[on] = np.arange(len(on))
        lo_v, hi_v = self._apply_bad_display(lo_v, hi_v, rect_masks, lo_v.shape[1], px_per_uv, where)
        lim = (CLIP_ROWS * row_h / 2 / np.maximum(px_per_uv, 1e-12))[:, None]  # a spike must not run through the neighbouring rows
        lo_v, hi_v = np.clip(lo_v, -lim, lim), np.clip(hi_v, -lim, lim)
        verts = strip_vertices(lo_v, hi_v, width, np.array([centres[k] for k in on], np.float32), px_per_uv)
        return dict(key=key, vertices=verts, color=color, rows=list(on))

    def _overview(self, bins: int = 400) -> dict:
        masks = self.masks_final or self.masks_raw
        key = getattr(self, "_dens_key", None)  # the masks do not change while the person looks around: the strip is computed once, not at every frame
        if key is None or key[0] is not masks or key[1:] != (len(masks), self.duration, bins):
            self._dens_key = (masks, len(masks), self.duration, bins)
            self._dens = qv.overview_strip(masks, self.duration, bins, len(self.names)) if masks else np.zeros(bins)
        dens = self._dens
        vp = self.vp(0)
        blocks = [dict(x0=l.start / self.duration, x1=(l.end if l.end is not None else l.start) / self.duration, color=TRACK_COLORS.get(l.track, "#667789"),
                       lane=max(LANES.index(LANE_OF.get(l.track, "manual")) - 1, 0), flag=l.end is None) for l in self.labels if self.lane_of(l.track) >= 0]
        recs = [dict(x0=b["t0"] / self.duration, x1=b["t1"] / self.duration, kind=b["kind"], label=b["label"]) for b in self.timeline.bands(0.0, self.duration)] \
            if len(self.timeline.segments) > 1 else []
        return dict(density=dens, bins=bins, labels=blocks, view=(vp.t0 / self.duration, vp.t1 / self.duration), records=recs,
                    cursor=None if self.cursor is None else self.cursor / self.duration)

    def _status(self) -> str:
        l, r = self.split.left, self.split.right
        parts = [f"{MODE_NAMES.get(self.mode, self.mode)} · 视窗 {_span_text(l.span)}" + (f" | 右 {_span_text(r.span)}" if self.mode in ("split", "diff") and abs(r.span - l.span) > 1e-6 else "")]
        if self.mode in ("split", "diff"):
            off = [k for k, v in (("时间", self.split.link["time"]), ("光标", self.split.link["cursor"]), ("幅值", self.split.link["gain"])) if not v]
            parts.append("两窗联动" if not off else "不联动：" + "、".join(off))
        parts.append(self.clock_summary())
        panes = (0, 1) if self.mode == "split" else (0,)
        for p in panes:
            tag = ("左窗 " if p == 0 else "右窗 ") if len(panes) == 2 else ""
            kind, src = self.effective_montage(p), self.pane_source(p)
            if src.reference != "system":
                parts.append(f"{tag}信号已是{REFERENCE_NAMES.get(src.reference, src.reference)}")
            if kind in ICA_KINDS:
                gone = f"，已去除 {sorted(i + 1 for i in self.ica_removed)}" if kind == "ica_clean" else ""
                parts.append(f"{tag}ICA{'成分' if kind == 'ica' else '去除后'}（回顾性，仅显示，不保存{gone}）")
            elif kind != "as_recorded":
                parts.append(f"{tag}导联:{kind}（仅显示）")
            if self.pane_filter[p].active:
                parts.append(f"{tag}显示滤波（不写入数据）")
        return "    ".join(parts)


class _Pending(Exception):
    pass


MODE_NAMES = {"single": "单窗", "split": "分屏", "overlay": "叠加", "diff": "差值"}


def _span_text(s: float) -> str:
    """The length of the view for the status line: 0.03 秒 / 12.5 秒 / 4.0 分钟 / 2.5 小时."""
    if s < 1:
        return f"{s:.3f} 秒"
    if s < 120:
        return f"{s:.1f} 秒"
    if s < 7200:
        return f"{s / 60:.1f} 分钟"
    return f"{s / 3600:.1f} 小时"
