"""Compose the steps: quality fit (first round), streaming run, residual check (second round), snapshots and on-demand preview.

Facts measured in P0 that shape this module (docs/p0_findings.md): linear filter steps, masks and the average reference can be
previewed from a window with 10-20 s of warm-up; **ASR cannot** (its state is the calibration done on the first clean data), so the
calibration is stored as a fitted state and injected into previews. Snapshots S2..S6 can be tapped; S7 is the stored final signal.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .engine.channel_quality import ClipTracker, ResidualChannelHandler, classify_rows, common_mode_flags, estimate_clip_limits, final_quality, intervals, raw_detector, stuck_channels
from .masks import QC_VERSION
from .engine.quality import CausalQuality, initial_rows
from .engine.repair import spatial_weights
from .engine.signal import output_rate, split_design
from .montage import dropped_masks, kept_names, output_names, pairing_of, stage_names
from .steps import Asr, Block, HpNotch, LpDecimate, MaskTracker, Reference, Repair, Step

SNAPSHOTS = {"S1": "原始（质量掩码为叠加层）", "S2": "坏道置零/插值", "S3": "高通 + 陷波", "S4": "去伪迹 (ASR)", "S5": "重参考",
             "S6": "低通 + 降采样", "S7": "残余复检（最终）"}


DEFAULT_ORDER = ("repair", "hp_notch", "asr", "reref")
TAP_KEYS = {"repair": "S2", "hp_notch": "S3", "asr": "S4", "reref": "S5"}
ORDER_WORDS = {"repair": "interpolate", "hp_notch": "highpass_notch", "asr": "asr", "reref": "reference"}


def order_problems(order, asr_on: bool = True) -> list[str]:
    """Hard rules for the order of the middle steps. S1 (masks) is always first and S6 (low-pass + decimation) always last."""
    problems = []
    if sorted(order) != sorted(DEFAULT_ORDER):
        problems.append("步骤顺序必须恰好包含 repair、hp_notch、asr、reref 各一次")
        return problems
    if order.index("asr") < order.index("hp_notch"):
        problems.append("去伪迹（ASR）必须在高通+陷波之后：ASR 的校准假设信号已去除直流偏移和工频")
    return problems


# ------------------------------------------------------------------------------------------------ first round
def diagnostic_detector(fs, names, config, limits=None):
    return CausalQuality(fs, names, dict(config["quality"], raw_extreme_guard=True, common_removal=True), limits, highpass_hz=config["quality"].get("pre_highpass_hz", .5))


def residual_detector(config, names, out_fs):
    # already filtered: do not notch twice or read processed values as ADC rails
    return CausalQuality(out_fs, names, dict(config["quality"], pre_notch=False))


def adc_limits(gains_uv_per_count) -> list[tuple[float, float, float]]:
    """ADC rail limits per channel for the saturation test: +-32768 counts, tolerance one count."""
    return [(-32768 * g, 32767 * g, g) for g in gains_uv_per_count]


@dataclass
class QcFit:
    masks: list[dict]  # raw hard faults (invalid/unknown): channels are quarantined through the whole chain; ``start`` gates, ``lead`` is how far the evidence reaches back
    calibration: list[dict]  # additional distrust (suspect included): excluded from ASR calibration and interpolation donors
    flags: list[dict] = field(default_factory=list)  # raw suspects that do not gate anything: the common-mode flag (all channels at once)
    clip: dict | None = None  # where the signal clips, estimated from the record (None: not estimated)


def fit_qc(read, samples: int, fs: float, names: list[str], config: dict, limits=None, chunk_seconds: float = 60.0, progress=None) -> QcFit:
    """First quality round over the whole record, streamed in chunks (the decisions do not depend on the chunk size).
    ``read(a, b)`` returns a (channels, n) float array in uV. With ``limits`` (the ADC's range per channel) the level at which the signal really clips is first
    estimated from the record (one extra pass, ``quality.clip_estimate``)."""
    clip = None
    manual = int(config["quality"].get("clip_level_counts", 0) or 0)  # a level the person set wins over the estimate
    if limits is not None and (manual > 0 or config["quality"].get("clip_estimate", True)):
        limits, clip = estimate_clip_limits(read, samples, fs, limits, chunk_seconds, int(config["quality"].get("clip_tolerance_counts", 3)),
                                            progress=(lambda f: progress(0.15 * f)) if progress and not manual else None, manual_level=manual)
    base = 0.15 if clip is not None and progress and clip.get("source") != "manual" else 0.0
    q = config["quality"]
    per_sample = limits is not None and bool(q.get("clip_per_sample", True))  # clipping is judged sample by sample (ClipTracker), not by the 2 s window of the detector
    # one switch for the whole-head events: the swing of the common signal and the clipping of many channels at once are "episodes" (flagged, the signal is kept);
    # switched off, clipping is zeroed per plateau (or only flagged: ``clip_policy`` flag), as before
    policy = "episode" if q.get("common_mode_enabled", True) else ("flag" if q.get("clip_policy", "zero") == "flag" else "zero")
    clips = (ClipTracker(fs, names, limits, q.get("clip_hold_seconds", 0.1), q.get("clip_min_samples", 2),
                         q.get("clip_episode_fraction", 0.5) if policy == "episode" else None, q.get("clip_episode_hold_seconds", 1.0)) if per_sample else None)
    raw = raw_detector(fs, names, config, None if per_sample else limits)
    diag = diagnostic_detector(fs, names, config, limits)  # (the calibration still keeps away from every window that touches the clip level)
    raw_rows = initial_rows(names, config["quality"]["window_seconds"])
    diag_rows = initial_rows(names, config["quality"]["window_seconds"])
    step = max(1, round(fs * chunk_seconds))
    for a in range(0, samples, step):
        x = read(a, min(samples, a + step))
        raw_rows.extend(raw.feed(x))
        diag_rows.extend(diag.feed(x))
        if clips is not None:
            clips.feed(x)
        if progress:
            progress(base + (1.0 - base) * min(1.0, (a + step) / samples))
    classify_rows(raw_rows, hard=True)
    classify_rows(diag_rows)
    masks, flags = intervals(raw_rows), common_mode_flags(raw_rows)
    # what is large in a channel once the common signal is taken away: suspect (the signal is kept), shown with the other marks
    flags += [dict(i, status="suspect") for i in intervals(diag_rows, ("suspect",)) if "high_amplitude" in i["reason"]]
    if clips is not None:
        found = clips.finish()
        if policy == "flag":  # keep the signal, only say where it clips
            flags += [dict(i, status="suspect") for i in found]
        elif policy == "episode":
            # what the whole-head episodes leave of the plateaus is mostly short: pieces of the peaks of a swing that did not reach the level in half of the channels at the
            # same sample. Only a channel that stays at the limit for ``clip_channel_min_seconds`` is a mask (stuck_channels); the blips keep the signal and are flagged.
            m_, f_ = stuck_channels(found, float(q.get("clip_channel_min_seconds", 0.5)), float(q.get("clip_episode_hold_seconds", 1.0)))
            masks += m_
            flags += f_
        else:  # zero: every plateau
            masks += found
        # the whole-head episodes: one note for every channel (suspect: the signal is kept); ``blind`` says whether the model is blinded by it (detectors/base.py)
        flags += [dict(channel=n, start=a, end=b, reason="clip_episode", status="suspect", lead=0.0, blind=bool(q.get("clip_episode_blind", True)))
                  for a, b in clips.episodes for n in names]
        masks.sort(key=lambda r: (r["start"], r["channel"]))
    # a channel that carries the common signal the other way round (gain about -1: recorded against another reference, or the reference itself): the average
    # reference takes it out of its mean from the moment it is known (the same list as the calibration: ``MaskTracker`` reads the reason), it is no interpolation donor
    # and not in the ASR calibration, and the person is shown it. It stays what it is in the signal: after any reference it still carries the swing twice.
    anti = [dict(channel=n, start=t, end=samples / fs, reason="anti_phase", status="suspect", lead=0.0) for n, t in diag.anti_since.items()] if q.get("exclude_anti_phase", True) else []
    return QcFit(masks, intervals(diag_rows, ("invalid", "unknown", "suspect")) + anti, flags + anti, clip)


def fit_asr(read, samples: int, fs: float, names: list[str], config: dict, qc: QcFit, chunk_seconds: float = 10.0, progress=None, cancelled=None) -> dict | None:
    """The stored ASR calibration of this configuration: run the chain over the start of the record only until ASR has calibrated
    (the calibration is the one the full run would make: same steps, same masks). None when the record has too little clean data."""
    pipe = Pipeline(fs, names, config, qc.masks, qc.calibration, None)
    if pipe.asr is None:
        return None
    step = max(1, round(fs * chunk_seconds))
    for a in range(0, samples, step):
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
        pipe.process(read(a, min(samples, a + step)))
        state = pipe.asr.fitted_state()
        if state is not None:
            return state
        if progress:
            progress(min(1.0, (a + step) / samples))
    return None


# ------------------------------------------------------------------------------------------------ the pipeline
class Pipeline:
    """Steps S1-S6 for one record. ``process`` takes consecutive chunks of any size and returns the decimated signal."""

    def __init__(self, fs: float, names: list[str], config: dict, masks: list[dict], calibration: list[dict], asr_state: dict | None = None,
                 taps: tuple[str, ...] = (), sinks: dict | None = None):
        self.fs, self.names, self.cfg = fs, list(names), config
        p = config["processing"]
        pre, post, factor, settling = split_design(fs, p)
        self.factor, self.settling_seconds = factor, settling
        self.settling_samples = round(settling * fs)
        self.actions: list[dict] = []
        self.filter_resets: list[dict] = []
        n = len(names)
        # the electrodes the person does not trust for the whole record (repair.dropped_channels): their rows go through the chain and stay in every snapshot and in the
        # result (the same rows for every person), but nothing else leans on them: not in the mean of the reference, no interpolation donor, no ASR (noref, caution,
        # Asr.blocked); their own masks do not make them "bad" (they would take a place of interpolation_max_bad from the channels that are repaired). What their rows
        # carry: repair.dropped_fill (their own filtered signal, the others interpolated, or zero), applied from S3 on.
        self.kept = kept_names(config, self.names)
        self.dropped_idx = [i for i, nm in enumerate(self.names) if nm not in self.kept]
        if self.dropped_idx:
            masks = [m for m in masks if not m.get("channel") or m["channel"] in self.kept]
        self.tracker = MaskTracker(fs, names, masks, calibration)
        for i in self.dropped_idx:
            self.tracker.caution_counts[i] += 1
            self.tracker.noref_counts[i] += 1
        self.fill_mode = config["repair"].get("dropped_fill", "filtered") if self.dropped_idx else None
        self.fill_used = self.fill_mode
        self.fill = None  # (rows of the dropped electrodes: what they are made of, from S3 on)
        if self.fill_mode in ("interpolate", "zero"):
            self.fill = np.zeros((len(self.dropped_idx), n))
            if self.fill_mode == "interpolate":
                bad = np.zeros(n, bool)
                bad[self.dropped_idx] = True
                rep = dict(config["repair"], interpolation_max_bad=len(self.dropped_idx))
                w = spatial_weights(self.names, bad, rep)
                if w is None:  # (too few electrodes with a position left, or a dropped one without a position): zero
                    self.fill_used = "zero"
                else:
                    self.fill = w[self.dropped_idx]
        self.repair = Repair(names, config["repair"], fs, self.actions)
        self.repair.enabled = bool(config["repair"].get("enabled", True))
        self.hp = HpNotch(pre, n)
        self.hp.enabled = len(pre) > 0
        self.asr = Asr(names, config, fs, self.settling_samples, calibration) if config["repair"]["asr"] else None
        if self.asr is not None:
            self.asr.load_state(asr_state)
        self.reref = Reference(p["reference"], names, fs, self.actions, p.get("robust_window_seconds", 10.0), p.get("robust_z", 5.0),
                               p.get("robust_iterations", 3))
        self.lp = LpDecimate(post, n, factor, p["reference"])
        self.lp.enabled = len(post) > 0 or factor > 1
        if self.asr is not None and self.dropped_idx:
            self.asr.blocked = True
        if self.dropped_idx:
            self.repair.dropped = np.zeros(n, bool)
            self.repair.dropped[self.dropped_idx] = True
        self.order = list(p.get("order", DEFAULT_ORDER))
        problems = order_problems(self.order, bool(self.asr))
        if problems:
            raise ValueError("; ".join(problems))
        self.pairing = pairing_of(config, self.names)  # bipolar: the S5 / S6 snapshots and the result are the preset's pairs (montage.py)
        if self.pairing is not None:
            if self.order != list(DEFAULT_ORDER):
                raise ValueError("双极参考只能用默认的步骤顺序（参考在去伪迹之后）")
            if not self.pairing.names:
                raise ValueError("双极：给定的电极对没有一对能用（电极都不在记录里）")
        by_name = {"repair": self.repair, "hp_notch": self.hp, "asr": self.asr, "reref": self.reref}
        self.steps: list[Step] = [self.tracker] + [by_name[n] for n in self.order if by_name[n] is not None] + [self.lp]
        self.taps = {t: [] for t in taps}
        self.sinks = dict(sinks or {})  # key -> callable(chunk): a snapshot consumed as it is produced (nothing is kept)

    @property
    def causal(self) -> bool:
        return all(s.causal for s in self.steps if s.enabled)

    def describe(self) -> list[dict]:
        return [s.describe() for s in self.steps]

    def tap_rows(self, key: str) -> int:
        """How many rows the snapshot ``key`` has: the electrodes, or the pairs of a bipolar run from S5 on."""
        return len(stage_names(self.cfg, self.names, key))

    def _filled(self, x: np.ndarray) -> np.ndarray:
        """The rows of the dropped electrodes as repair.dropped_fill makes them (a copy; the chain's own state is untouched)."""
        if self.fill is None:
            return x
        y = x.copy()
        y[self.dropped_idx] = self.fill @ x
        return y

    def _tap(self, key: str, x: np.ndarray) -> None:
        if key not in ("S1", "S2"):  # (from S3 on: the rows of the dropped electrodes as the table says)
            x = self._filled(x)
        if self.pairing is not None and key in ("S5", "S6"):
            x = self.pairing.apply(x)
        if key in self.taps:
            self.taps[key].append(x.copy())
        if key in self.sinks:
            self.sinks[key](x)

    def process(self, x: np.ndarray, stop_after: str | None = None) -> np.ndarray:
        """``stop_after``: a snapshot key (S2 ... S5): the steps after it are not run (the output is empty); the quality and ASR bookkeeping goes on."""
        if x.ndim != 2 or len(x) != len(self.names):
            raise ValueError("channel geometry mismatch")
        if not np.isfinite(x).all():
            raise ValueError("non-finite input: explicit segmentation is required before processing")
        out = []
        for b in self.tracker.blocks(x):
            if b.changed.any():  # quarantine entry/recovery: reset filter states of the changed channels
                self.lp.reset(b.changed)
                self.hp.reset(b.changed)
                if self.asr:
                    self.asr.on_change(b.start)
                affected = self.names if self.cfg["processing"]["reference"] in ("average", "robust") else [self.names[i] for i in np.flatnonzero(b.changed)]
                from .engine.repair import add_interval
                add_interval(self.filter_resets, b.start / self.fs, (b.start + self.settling_samples) / self.fs, "filter_recovery", affected)
            self._tap("S1", b.x)
            stopped = False
            for name in self.order:  # the snapshot keys belong to the steps, not to the positions
                step = {"repair": self.repair, "hp_notch": self.hp, "asr": self.asr, "reref": self.reref}[name]
                if step is not None:
                    b = step.process(b)
                self._tap(TAP_KEYS[name], b.x)
                if stop_after == TAP_KEYS[name]:
                    stopped = True
                    break
            if not stopped:
                y = self.lp.process(b)
                self._tap("S6", y)
                out.append(self._filled(y))
            if self.asr:
                self.asr.observe(b, self.tracker)
        return np.concatenate(out, axis=1) if out else np.empty((len(self.names), 0))

    def snapshot(self, key: str) -> np.ndarray:
        parts = self.taps[key]
        return np.concatenate(parts, axis=1) if parts else np.empty((self.tap_rows(key), 0))

    def report(self) -> dict:
        counts = dict(interpolated=self.repair.counts["interpolated"], masked_placeholder=self.repair.counts["masked_placeholder"])
        if self.asr:
            counts.update(self.asr.counts)
        robust = dict(zip(self.names, (self.reref.excluded_samples / self.fs).tolist())) if self.reref.mode == "robust" else None
        dropped = None if not self.dropped_idx else dict(channels=[self.names[i] for i in self.dropped_idx], fill=self.fill_mode, fill_used=self.fill_used,
                                                         asr_applied=False if self.asr is not None else None)
        derivation = None if self.pairing is None else dict(self.pairing.to_json(), kind="bipolar", made="after the residual check, from the electrode signal",
                                                            residual_check_on="electrodes", preset=self.cfg["processing"].get("bipolar_preset", "banana"))
        return dict(methods=self.cfg, seconds={k: v / self.fs for k, v in counts.items()}, actions=self.actions, robust_reference_excluded_seconds=robust, dropped=dropped,
                    reference_derivation=derivation,
                    asr_masks=self.asr.masks if self.asr else [], filter_resets=self.filter_resets,
                    filter_settling_seconds=self.settling_seconds, causal=self.causal, steps=self.describe(),
                    processing_order="protect_" + "_".join(ORDER_WORDS[n] for n in self.order) + "_lowpass_decimate",
                    step_order=list(self.order),
                    asr_state_at_end=bool(self.asr and (self.asr.asr.active or self.asr.asr.excess)),
                    asr_status=("disabled" if not self.asr else "ready" if self.asr.asr.reference is not None else "insufficient_past_clean_data"))


class ResidualStage(Step):
    """Second round on the final signal: what is still wrong becomes masks and flags (an audit of the output). With ``processing.residual_apply`` the channels it
    judges invalid are also zeroed / interpolated forward in time in the output, as the legacy engine did; by default the signal passes unchanged (the audit
    changed 0.1 % of the samples on real records, and "fixing" what a soft rule found in the output is not what a check is for)."""
    name, label = "residual", "残余复检（第二轮）"

    def __init__(self, names, config, protected=(), warmup_seconds=0.0, out_fs=None):
        self.config = config
        self.enabled = bool(config["processing"].get("residual_enabled", False))
        self.apply = bool(config["processing"].get("residual_apply", False))
        out_fs = out_fs or config["processing"]["output_hz"]
        self.detector = residual_detector(config, names, out_fs)
        self.handler = ResidualChannelHandler(names, out_fs, config["repair"], protected, warmup_seconds)
        self.rows = initial_rows(names, config["quality"]["window_seconds"])

    def process(self, y: np.ndarray) -> np.ndarray:
        if not self.enabled:  # no second round: the signal passes, there are no residual rows
            return y
        rows = self.detector.feed(y)
        out = self.handler.apply(y, rows)  # (it also classifies the rows: warm-ups and the stretches the first round already masked are not judged)
        self.rows.extend(rows)
        if not self.apply:  # an audit: the signal is not touched, and nothing is recorded as zeroed or reconstructed
            self.handler.actions.clear()
            return y
        return out


# ------------------------------------------------------------------------------------------------ whole record
@dataclass
class Fitted:
    """Everything a preview needs besides the raw signal."""
    names: list[str]
    fs: float
    config: dict
    masks: list[dict]
    calibration: list[dict]
    asr: dict | None
    qc_version: int = 1  # the rules of the first quality round the masks were made with (masks.py); a result of other rules is not "fresh"
    output_names: list[str] | None = None  # the rows of the final signal when they are not the electrodes (the pairs of a bipolar run); None: ``names``
    flags: list[dict] = field(default_factory=list)  # the first round's suspect intervals (the common-mode flag), as the quality check made them

    @property
    def rows(self) -> list[str]:
        """The rows of the stored final signal (a table that has no ``output_names`` yet says what its configuration makes)."""
        return list(self.output_names or output_names(self.config, self.names))

    def to_json(self) -> dict:
        return dict(names=self.names, fs=self.fs, config=self.config, masks=self.masks, calibration=self.calibration, asr=self.asr, output_names=self.output_names,
                    qc_version=self.qc_version, flags=self.flags)

    @classmethod
    def from_json(cls, d: dict) -> "Fitted":
        from .config import complete
        return cls(d["names"], d["fs"], complete(d["config"]), d["masks"], d["calibration"], d["asr"], d.get("qc_version", 1), d.get("output_names"), d.get("flags", []))  # (a result of before the pairs: the electrodes)


@dataclass
class RunResult:
    signal: np.ndarray  # final (S7) signal, float32, (channels, n_out)
    fitted: Fitted
    report: dict
    quality_masks: list[dict]
    quality_flags: list[dict]
    residual_rows: list[dict] = field(default_factory=list)


def run_to_step(read, samples: int, fs: float, names: list[str], config: dict, qc: QcFit, upto: str, sinks: dict, *, chunk_seconds: float | None = None, progress=None,
                cancelled=None) -> None:
    """Stream a whole record through the steps up to the snapshot ``upto`` (S2 ... S6), handing every snapshot of ``sinks`` its chunks as they are produced.
    The ASR calibrates on the way, as in the final run (so what is seen here is what the final run will make)."""
    chunk = max(1, round(fs * (chunk_seconds or config["processing"]["chunk_seconds"])))
    pipe = Pipeline(fs, names, config, qc.masks, qc.calibration, None, sinks=sinks)
    stop = None if upto == "S6" else upto
    for a in range(0, samples, chunk):
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
        pipe.process(read(a, min(samples, a + chunk)), stop_after=stop)
        if progress:
            progress(min(1.0, (a + chunk) / samples))


def run_record(read, samples: int, fs: float, names: list[str], config: dict, *, limits=None, qc: QcFit | None = None, chunk_seconds: float | None = None,
               protect_residual: bool = True, taps: tuple[str, ...] = (), sinks: dict | None = None, progress=None, out=None) -> RunResult:
    """Fit the first quality round (unless ``qc`` is given), stream the record through S1-S6 and the residual stage.

    ``out``: optional preallocated (channels, n_out) float32 array (e.g. a memmap) that receives the final signal.
    """
    p = config["processing"]
    chunk = max(1, round(fs * (chunk_seconds or p["chunk_seconds"])))
    if qc is None:
        qc = fit_qc(read, samples, fs, names, config, limits, progress=(lambda f: progress(0.4 * f)) if progress else None)
    pipe = Pipeline(fs, names, config, qc.masks, qc.calibration, taps=taps, sinks=sinks)
    settling = pipe.settling_seconds
    protected = []
    if protect_residual:
        protected = [dict(x, end=x["end"] + settling) for x in qc.masks]
    whole = dropped_masks(config, names, samples / fs)
    protected += whole  # (the residual check does not judge the rows of the dropped electrodes: they are masked as a whole)
    stage = ResidualStage(pipe.names, config, protected, max(p["warmup_seconds"], settling) if protect_residual else 0.0, out_fs=output_rate(p, fs))
    factor = pipe.factor
    n_out = (samples + factor - 1) // factor
    # a bipolar run works on electrodes to the end and makes the pairs from the finished signal (montage.py): the result is then written below
    final = np.empty((len(pipe.names), n_out), np.float32) if pipe.pairing is not None or out is None else out
    pos = 0
    for a in range(0, samples, chunk):
        y = stage.process(pipe.process(read(a, min(samples, a + chunk))))
        final[:, pos:pos + y.shape[1]] = y
        pos += y.shape[1]
        if progress:
            progress(0.4 + 0.6 * min(1.0, (a + chunk) / samples))
    if pos != n_out:
        raise RuntimeError(f"output length {pos} != expected {n_out}")
    if pipe.pairing is not None:
        pairs = pipe.pairing.apply(final).astype(np.float32)
        if out is not None:
            out[:] = pairs
            pairs = out
        final = pairs
    report = pipe.report()
    report["residual_handler_actions"] = stage.handler.actions
    duration = samples / fs
    warmup = max(p["warmup_seconds"], settling)
    classify_rows(stage.rows)  # as the legacy Stage 3 did before summarising: the warm-up rows have no severity yet
    masks, flags = final_quality(pipe.names, [], duration, qc.masks + whole, stage.rows, dict(report, actions=report["actions"] + stage.handler.actions), warmup, qc.flags)
    fitted = Fitted(list(names), fs, copy.deepcopy(config), qc.masks, qc.calibration, pipe.asr.fitted_state() if pipe.asr else None, QC_VERSION,
                    list(pipe.pairing.names) if pipe.pairing is not None else None, qc.flags)
    report["quality_clip"] = qc.clip
    res = RunResult(final, fitted, report, masks, flags, stage.rows)
    res.taps = {k: pipe.snapshot(k) for k in taps}  # type: ignore[attr-defined]
    return res


# ------------------------------------------------------------------------------------------------ on-demand preview
def _shift(rows: list[dict], a: float, b: float) -> list[dict]:
    out = []
    for r in rows:
        if r["end"] <= a or r["start"] >= b:
            continue
        out.append(dict(r, start=max(r["start"], a) - a, end=min(r["end"], b) - a))
    return out


def preview(read, samples: int, fitted: Fitted, t0: float, t1: float, keys=("S1", "S2", "S3", "S4", "S5", "S6"), warmup: float = 20.0) -> dict[str, np.ndarray]:
    """Snapshot signals for [t0, t1) seconds, computed from a window that starts ``warmup`` seconds earlier.

    S1-S5 are at the input rate, S6 at the output rate. The window starts on a whole second (and a multiple of the decimation
    factor) so the update grid matches the full run; the stored masks are shifted into the window and the stored ASR calibration
    is injected. The first ``settling`` seconds of any window are not reliable; ``warmup`` must cover them.
    """
    fs = fitted.fs
    cfg = fitted.config
    _, _, factor, settling = split_design(fs, cfg["processing"])
    grid = max(1, round(fs))
    unit = grid * factor // math.gcd(grid, factor)
    a = max(0, int(math.floor((t0 - warmup) * fs / unit)) * unit)
    b = min(samples, int(math.ceil(t1 * fs)))
    pipe = Pipeline(fs, fitted.names, cfg, _shift(fitted.masks, a / fs, b / fs), _shift(fitted.calibration, a / fs, b / fs), fitted.asr, taps=tuple(keys))
    pipe.process(read(a, b))
    lo, hi = int(round(t0 * fs)) - a, int(round(t1 * fs)) - a
    out = {}
    for k in keys:
        arr = pipe.snapshot(k)
        out[k] = arr[:, lo // factor: -(-hi // factor)] if k == "S6" else arr[:, lo:hi]
    return out


def save_result(res: RunResult, folder: str | Path) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / "processed.npy", res.signal)
    (folder / "fitted.json").write_text(json.dumps(res.fitted.to_json(), ensure_ascii=False), encoding="utf-8")
    (folder / "report.json").write_text(json.dumps(res.report, ensure_ascii=False, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)), encoding="utf-8")
    (folder / "quality.json").write_text(json.dumps(dict(masks=res.quality_masks, flags=res.quality_flags), ensure_ascii=False), encoding="utf-8")
