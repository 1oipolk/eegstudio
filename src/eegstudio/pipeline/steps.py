"""Pipeline steps as separate operators on blocks of samples.

This is the legacy ``CausalRepairFilter`` loop split into independent steps. The segmentation into blocks, the filter-state resets at
bad-channel changes, the ASR validity rules and the reference rule are ported one to one, so the composition reproduces the frozen
legacy output exactly (``tests/test_pipeline_golden.py``).

    S1 MaskTracker   quality masks -> per-block ``bad`` flags (the signal is unchanged; the masks are the product of this step)
    S2 Repair        bad channels -> zero or same-time inverse-distance interpolation
    S3 HpNotch       0.5 Hz high-pass + mains notch (causal)
    S4 Asr           optional, past-calibrated Artifact Subspace Reconstruction (causal); calibration is a stored, fitted state
    S5 Reference     preserve | average over healthy channels
    S6 LpDecimate    anti-alias low-pass + integer decimation

``causal`` is declared per step; the pipeline is "causal" only if every enabled step is.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .engine.repair import PastASR, add_interval, spatial_weights
from .engine.signal import CausalFilter


@dataclass
class Block:
    x: np.ndarray  # (channels, n) current signal
    start: int  # sample index (input rate) of the first sample
    end: int
    bad: np.ndarray  # bool per channel: masked or non-finite in this block
    changed: np.ndarray  # bool per channel: bad state differs from the previous block
    caution: np.ndarray  # bool per channel: calibration-grade distrust (excluded from interpolation donors)
    noref: np.ndarray | None = None  # bool per channel: not part of the mean the average reference takes (a channel that carries the common signal the other way round)


class Step:
    name = "step"
    label = ""
    causal = True
    enabled = True

    def describe(self) -> dict:
        return dict(name=self.name, label=self.label, causal=self.causal, enabled=self.enabled)


# ------------------------------------------------------------------------------------------------ S1
class MaskTracker(Step):
    name, label = "qc_mask", "坏道质量掩码"

    def __init__(self, fs: float, names: list[str], masks: list[dict], calibration: list[dict], grid: int | None = None):
        self.fs, self.names = fs, list(names)
        self.grid = grid or max(1, round(fs))
        self.events, self.caution_events, self.noref_events = {}, {}, {}
        for item in masks:
            for i in self._indices(item):
                self.events.setdefault(round(item["start"] * fs), []).append((i, 1))
                self.events.setdefault(round(item["end"] * fs), []).append((i, -1))
        for item in calibration:
            for i in self._indices(item):
                self.caution_events.setdefault(round(item["start"] * fs), []).append((i, 1))
                self.caution_events.setdefault(round(item["end"] * fs), []).append((i, -1))
                if "anti_phase" in item.get("reason", ""):  # (the same list carries it: a channel the reference must not take in)
                    self.noref_events.setdefault(round(item["start"] * fs), []).append((i, 1))
                    self.noref_events.setdefault(round(item["end"] * fs), []).append((i, -1))
        self.boundaries = sorted(set(self.events) | set(self.caution_events))
        self.event_index = 0
        n = len(names)
        self.counts, self.caution_counts, self.noref_counts = np.zeros(n, int), np.zeros(n, int), np.zeros(n, int)
        self.last_bad = np.zeros(n, bool)
        self.position = 0

    def _indices(self, item):
        if not item.get("channel"):
            return range(len(self.names))
        return [self.names.index(item["channel"])] if item["channel"] in self.names else []

    def blocks(self, x: np.ndarray):
        """Yield blocks split at mask boundaries and at whole seconds (so decisions never depend on the I/O chunk size)."""
        offset = 0
        while offset < x.shape[1]:
            while self.event_index < len(self.boundaries) and self.boundaries[self.event_index] <= self.position:
                b = self.boundaries[self.event_index]
                for i, d in self.events.get(b, []):
                    self.counts[i] += d
                for i, d in self.caution_events.get(b, []):
                    self.caution_counts[i] += d
                for i, d in self.noref_events.get(b, []):
                    self.noref_counts[i] += d
                self.event_index += 1
            end = self.position + (x.shape[1] - offset)
            if self.event_index < len(self.boundaries):
                end = min(end, self.boundaries[self.event_index])
            end = min(end, (self.position // self.grid + 1) * self.grid)
            n = end - self.position
            raw = x[:, offset:offset + n].copy()
            bad = (self.counts > 0) | ~np.isfinite(raw).all(axis=1)
            changed = bad != self.last_bad
            self.last_bad = bad.copy()
            raw[~np.isfinite(raw)] = 0
            yield Block(raw, self.position, end, bad, changed, self.caution_counts > 0, self.noref_counts > 0)
            self.position = end
            offset += n

    def counts_after(self, position: int) -> np.ndarray:
        """Mask counts including the events that start exactly at ``position`` (what the next block will see)."""
        c = self.counts.copy()
        for i, d in self.events.get(position, []):
            c[i] += d
        return c


# ------------------------------------------------------------------------------------------------ S2
class Repair(Step):
    name, label = "repair", "坏道置零/插值"

    def __init__(self, names, repair_cfg, fs, actions: list | None = None):
        self.names, self.c, self.fs = list(names), repair_cfg, fs
        self.actions = actions if actions is not None else []  # shared with Reference, as in the legacy report
        self.counts = dict(interpolated=0, masked_placeholder=0)
        self.dropped = None  # bool per channel: the dropped electrodes (no donors, not counted as bad; set by the pipeline)

    def process(self, b: Block) -> Block:
        if not self.enabled or not b.bad.any():  # switched off: bad channels are only masked (the mask is the product of S1), not replaced
            return b
        n = b.end - b.start
        if self.dropped is None:
            weights = spatial_weights(self.names, b.bad | b.caution, self.c) if self.c["interpolate"] else None
        else:  # (the dropped electrodes: never donors, and they take no place of interpolation_max_bad)
            weights = spatial_weights(self.names, b.bad | (b.caution & ~self.dropped), self.c, self.dropped) if self.c["interpolate"] else None
        if weights is not None:
            b.x[b.bad] = (weights @ b.x)[b.bad]
            method = "spatial_idw"
            self.counts["interpolated"] += n
        else:
            b.x[b.bad] = 0
            method = "masked_placeholder"
            self.counts["masked_placeholder"] += n
        add_interval(self.actions, b.start / self.fs, b.end / self.fs, method, [self.names[i] for i in np.flatnonzero(b.bad)])
        return b


# ------------------------------------------------------------------------------------------------ S3
class HpNotch(Step):
    name, label = "hp_notch", "高通 + 工频陷波"

    def __init__(self, pre_sos, n_channels):
        self.filter = CausalFilter(pre_sos, n_channels, 1, "preserve")

    def reset(self, changed: np.ndarray) -> None:
        self.filter.zi[:, np.flatnonzero(changed), :] = 0

    def process(self, b: Block) -> Block:
        b.x = self.filter.apply(b.x)
        return b


# ------------------------------------------------------------------------------------------------ S4
class Asr(Step):
    name, label = "asr", "去伪迹（ASR，过去校准）"

    def __init__(self, names, cfg_all, fs, settling_samples, calibration: list[dict]):
        self.names, self.fs, self.cfg = list(names), fs, cfg_all["repair"]
        self.asr = PastASR(len(names), cfg_all["repair"])
        self.grid = max(1, round(fs))
        self.pending, self.pending_clean = [], True
        self.masks = []
        self.counts = dict(asr_reconstructed=0, asr_excess=0)
        self.settling = settling_samples
        self.valid_after = settling_samples
        self.ranges = []
        for row in sorted(calibration, key=lambda r: r["start"]):
            a, b = round(row["start"] * fs), round(row["end"] * fs)
            if self.ranges and a <= self.ranges[-1][1]:
                self.ranges[-1][1] = max(b, self.ranges[-1][1])
            else:
                self.ranges.append([a, b])
        self.range_index = 0
        self.blocked = False  # (a dropped electrode: the reconstruction would mix it into the others; ASR is then not applied, as before 2026-12-09)

    def on_change(self, position: int) -> None:
        self.valid_after = position + self.settling

    # fitted state ---------------------------------------------------------------------------
    def fitted_state(self) -> dict | None:
        a = self.asr
        if a.reference is None:
            return None
        return dict(reference=a.reference.tolist(), threshold=a.threshold.tolist(), calibrated_at=a.calibrated_at)

    def load_state(self, state: dict | None) -> None:
        if state is None:
            return
        self.asr.reference = np.asarray(state["reference"], float)
        self.asr.threshold = np.asarray(state["threshold"], float)
        self.asr.calibrated_at = state["calibrated_at"]

    def process(self, b: Block) -> Block:
        self._input = b.x.copy()  # the filtered, un-reconstructed signal is what calibration and the next covariance use
        if self.asr.reference is not None and not self.blocked and not b.bad.any() and b.start >= self.valid_after:
            if self.asr.active:
                b.x = self.asr.R @ b.x
                self.counts["asr_reconstructed"] += b.end - b.start
                add_interval(self.masks, b.start / self.fs, b.end / self.fs, "asr_reconstructed", self.names)
            if self.asr.excess:
                self.counts["asr_excess"] += b.end - b.start
                add_interval(self.masks, b.start / self.fs, b.end / self.fs, "asr_excess_mask", self.names)
        return b

    def observe(self, b: Block, tracker: MaskTracker) -> None:
        """After a block: collect its input and, at each whole second, calibrate or update the reconstruction matrix."""
        self.pending.append(self._input)
        self.pending_clean &= not b.bad.any()
        position = b.end
        if position % self.grid:
            return
        clean = self.pending_clean and not self.blocked and not (tracker.counts_after(position) > 0).any() and position - self.grid >= self.valid_after
        while self.range_index < len(self.ranges) and self.ranges[self.range_index][1] <= position - self.grid:
            self.range_index += 1
        calibration_clean = self.range_index >= len(self.ranges) or self.ranges[self.range_index][0] > position
        if self.asr.reference is not None and not clean:
            self.asr.active = False
            self.asr.excess = False
            self.asr.R = np.eye(len(self.names))
        else:
            self.asr.update(np.concatenate(self.pending, axis=1), clean and calibration_clean, position / self.fs)
        self.pending, self.pending_clean = [], True


# ------------------------------------------------------------------------------------------------ S5
class Reference(Step):
    name, label = "reref", "重参考"

    """preserve | average (healthy channels) | robust | bipolar.

    ``bipolar`` changes nothing here: the chain keeps working on electrodes (a fault belongs to an electrode, interpolation needs its position) and the pairs are made
    from the finished signal (``Pipeline._tap`` for the S5 / S6 snapshots, ``run_record`` for the result; montage.py says why that is the same thing for S5 / S6).

    ``robust`` is a causal, PREP-style reference: once per second the trailing ``window_s`` seconds are used to find channels whose
    deviation is far above the others (robust z over channels, or flat), iterating "reference from the good channels -> re-judge the
    residuals"; the good set found from data up to the previous second is applied to the current second, so nothing from the future
    is used (the original PREP works on the whole recording and would be marked retrospective). Default off: P0.5 found no bad
    common reference in the available recordings and no downstream effect.
    """
    name, label = "reref", "重参考"

    def __init__(self, mode: str, names, fs, actions: list | None = None, window_s: float = 10.0, z: float = 5.0, iterations: int = 3):
        if mode not in ("preserve", "average", "robust", "bipolar"):
            raise ValueError(f"unsupported reference mode {mode!r}")
        self.mode, self.names, self.fs = mode, list(names), fs
        self.actions = actions if actions is not None else []
        self.enabled = mode != "preserve"
        self.window, self.z, self.iterations = max(2, round(window_s * fs)), z, iterations
        self.grid = max(1, round(fs))
        self.history: list[np.ndarray] = []
        self.good = np.ones(len(names), bool)
        self.excluded_samples = np.zeros(len(names), int)

    def _estimate(self) -> np.ndarray:
        n = len(self.names)
        X = np.concatenate(self.history, axis=1)[:, -self.window:]
        if X.shape[1] < 2 * self.grid or n < 4:
            return np.ones(n, bool)
        good = np.ones(n, bool)
        for _ in range(self.iterations):
            ref = X[good].mean(axis=0) if good.any() else X.mean(axis=0)
            s = (X - ref).std(axis=1)
            med = np.median(s)
            mad = max(1.4826 * np.median(np.abs(s - med)), 0.1 * med, 1e-9)
            bad = ((s - med) / mad > self.z) | (s < 0.05)
            good = ~bad
        return good if good.sum() >= max(2, n // 2) else np.ones(n, bool)  # never let a few outliers define "the rest are bad"

    def process(self, b: Block) -> Block:
        if self.mode == "average":
            healthy = ~b.bad
            if b.noref is not None and (healthy & ~b.noref).sum() >= 2:  # (a channel that carries the common signal the other way round makes the mean worse for all the others)
                healthy = healthy & ~b.noref
            if healthy.sum() >= 2:
                b.x = b.x - b.x[healthy].mean(axis=0, keepdims=True)
            else:
                b.x = np.zeros_like(b.x)
                add_interval(self.actions, b.start / self.fs, b.end / self.fs, "reference_unavailable", self.names)
        elif self.mode == "robust":
            self.history.append(b.x.copy())  # the signal before re-referencing is what the estimate is made from
            while sum(h.shape[1] for h in self.history) - self.history[0].shape[1] >= self.window:
                self.history.pop(0)
            healthy = ~b.bad & self.good
            if b.noref is not None and (healthy & ~b.noref).sum() >= 2:
                healthy = healthy & ~b.noref
            self.excluded_samples += (b.end - b.start) * (~self.good)
            if healthy.sum() >= 2:
                b.x = b.x - b.x[healthy].mean(axis=0, keepdims=True)
            else:
                b.x = np.zeros_like(b.x)
                add_interval(self.actions, b.start / self.fs, b.end / self.fs, "reference_unavailable", self.names)
            if b.end % self.grid == 0:  # new judgement for the NEXT second, from data up to and including this one
                self.good = self._estimate()
        return b


# ------------------------------------------------------------------------------------------------ S6
class LpDecimate(Step):
    name, label = "lp_decimate", "低通 + 降采样"

    def __init__(self, post_sos, n_channels, factor, reference_mode):
        self.filter = CausalFilter(post_sos, n_channels, factor, "preserve")
        self.reference_mode = reference_mode

    def reset(self, changed: np.ndarray) -> None:
        self.filter.zi[:, changed, :] = 0
        if self.reference_mode in ("average", "robust"):  # a changed channel changes the mean of every channel
            self.filter.zi[:] = 0

    def process(self, b: Block) -> np.ndarray:
        return self.filter.apply(b.x)
