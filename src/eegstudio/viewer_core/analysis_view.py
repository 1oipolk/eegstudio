"""Glue between the view model and ``analysis``: which span, which sources (A and, when a second step is shown, B), which channels.

Samples come from each source as it is (the montage chosen in the viewer applies because the reference changes the spectrum; the display
filter does NOT: an analysis of display-filtered data would show the filter, not the signal). Channels whose bad-stretch masks cover more
than 20 % of the span are left out of the average and reported.
"""
from __future__ import annotations

from ..pipeline.montage import split_pair
from . import analysis as an
from .display import apply_montage
from .viewmodel import ViewModel


class Analyzer:
    def __init__(self, vm: ViewModel, cache_size: int = 32):
        self.vm = vm
        self.cache: dict[tuple, an.AnalysisResult] = {}
        self.cache_size = cache_size
        self.compare = False  # False: only the pane in use; True: both panes side by side (A / B), both with the montage of the pane in use

    # ---------------------------------------------------------------- what to analyse
    def pane(self) -> int:
        """The pane the analysis works on: the one the person last clicked (a split view only; the other layouts have one pane)."""
        return self.vm.active_pane if self.vm.mode == "split" else 0

    def span(self) -> tuple[float, float, str]:
        """(t0, t1, origin): the box selection, else the current view of the pane in use; raises when that span is not analysable."""
        vm = self.vm
        if vm.selection is not None:
            t0, t1, origin = vm.selection[0], vm.selection[1], "选区"
        else:
            vp = vm.vp(self.pane())
            t0, t1, origin = vp.t0, vp.t1, "当前视图"
        t0, t1 = max(t0, 0.0), min(t1, vm.duration)
        if t1 - t0 < an.MIN_SECONDS:
            raise an.AnalysisError(f"{origin}太短（{t1 - t0:.1f} s）：至少 {an.MIN_SECONDS:g} s")
        if t1 - t0 > an.MAX_SECONDS:
            raise an.AnalysisError(f"{origin}太长（{(t1 - t0) / 60:.1f} 分钟）：请框选 {an.MAX_SECONDS / 60:g} 分钟以内的一段")
        return t0, t1, origin

    def rows(self) -> tuple[list[str], object]:
        """The rows (names, montage matrix) of the pane in use: what the analysis calculates and what the channel list offers."""
        vm = self.vm
        vm._ctx_pane = self.pane()
        try:
            return vm._rows()
        finally:
            vm._ctx_pane = None

    def montage(self) -> str:
        return self.vm.pane_montage[self.pane()]

    def keys(self) -> list[str]:
        vm = self.vm
        a, b = vm.pane_keys
        if vm.mode == "single" or a == b or not (self.compare and self.can_compare()):
            return [vm.pane_keys[self.pane()]]
        return [a, b]

    def can_compare(self) -> bool:
        """Two panes of different stages whose rows are the same kind (electrodes with electrodes, pairs with pairs): the sides share one set of rows."""
        vm = self.vm
        if vm.mode != "split" or vm.pane_keys[0] == vm.pane_keys[1]:
            return False
        return vm.base_names(vm.sources[vm.pane_keys[0]]) == vm.base_names(vm.sources[vm.pane_keys[1]])

    def bad_fraction(self, key: str, t0: float, t1: float) -> dict[str, float]:
        out: dict[str, float] = {}
        for m in self.vm._mask_source(key):
            if m.get("status", "invalid") not in ("invalid", "unknown"):
                continue
            ov = min(m["end"], t1) - max(m["start"], t0)
            if ov > 0:
                out[m["channel"]] = out.get(m["channel"], 0.0) + ov / (t1 - t0)
        return out

    def prepare(self, t0: float, t1: float) -> None:
        for k in self.keys():
            self.vm.sources[k].prepare(t0, t1)

    # ---------------------------------------------------------------- compute (may be slow for step sources: call prepare() first)
    def run(self, t0: float, t1: float, channel: str = "", params: an.SpectrumParams = an.SpectrumParams()) -> an.AnalysisResult:
        vm = self.vm
        keys = self.keys()
        cache_key = (tuple(keys), round(t0, 3), round(t1, 3), self.montage(), tuple(sorted(vm.exclude_from_average)), channel, params)
        if cache_key in self.cache:
            return self.cache[cache_key]
        names, matrix = self.rows()
        res = an.AnalysisResult(t0, t1, channel, params)
        for k in keys:
            src = vm.sources[k]
            base = vm.base_names(src)
            x = src.window(t0, t1)[[src.names.index(n) for n in base]].astype("float64")
            if matrix is not None:
                x = apply_montage(x, matrix)
            bad = self.bad_fraction(k, t0, t1)
            if matrix is None and any(split_pair(n) for n in names):  # rows that are pairs: as bad as the worse of their two electrodes (the masks are the electrodes')
                up = {c.upper(): v for c, v in bad.items()}
                bad = {n: max(up.get(e.upper(), 0.0) for e in (split_pair(n) or (n,))) for n in names}
            if matrix is not None:  # a derived row is as bad as the worst channel that feeds it
                bad = {n: max([bad.get(c, 0.0) for c, w in zip(base, matrix[i]) if w] or [0.0]) for i, n in enumerate(names)}
            side = an.analyse_side(k, src.label, x, src.fs, names, bad, channel, params)
            res.sides.append(side)
            if side.excluded:
                res.notes.append(f"{src.label}：{len(side.excluded)} 个通道被坏道掩码覆盖超过 20 %，未计入平均（{', '.join(side.excluded[:6])}{'…' if len(side.excluded) > 6 else ''}）")
        if len(res.sides) == 2 and res.sides[0].fs != res.sides[1].fs:
            res.notes.append(f"两侧采样率不同（{res.sides[0].fs:g} / {res.sides[1].fs:g} Hz）：频谱在各自的频率轴上比较")
        if len(self.cache) >= self.cache_size:
            self.cache.pop(next(iter(self.cache)))
        self.cache[cache_key] = res
        return res

    # ---------------------------------------------------------------- whole-record overview
    @staticmethod
    def _fingerprint(src) -> str:
        """Content-dependent tag (channel names + coarse level statistics) so a re-processed result never reuses an old overview."""
        import hashlib
        h = hashlib.sha1(",".join(src.names).encode())
        h.update(src.robust_amplitude().tobytes())
        h.update(src.baseline().tobytes())
        return h.hexdigest()

    def overview(self, key: str, cache_dir=None, bins: int = 400, progress=None, cancelled=None):
        src = self.vm.sources[key]
        if not src.uses_pyramid:
            raise an.AnalysisError("频谱概览只能用于原始或最终信号（按需计算的中间步骤太慢）")
        path = None
        if cache_dir is not None:
            path = an.overview_cache_path(cache_dir, key, src.duration, src.fs, bins, 8.0, an.SpectrumParams(), fingerprint=self._fingerprint(src))
            if path.exists():
                import numpy as np
                return np.load(path)
        db = an.spectrum_overview(src.window, src.fs, src.duration, len(src.names), bins=bins, progress=progress, cancelled=cancelled)
        if path is not None:
            import numpy as np
            path.parent.mkdir(parents=True, exist_ok=True)
            np.save(path, db)
        return db
