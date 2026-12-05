"""The sEEG processing chain: (S2 treatment of marked stretches), high-pass, (notch), low-pass + decimation, reference, and the HFO band-pass branch (Qt-free, streaming,
bounded memory). Every choice that changes WHEN the output is known is labelled **causal** or **non-causal** (``causality``), and there is a preset of defaults for each
(``PRESETS``: the person picks one at the start, then may change single options).

Main band (default 0.5-120 Hz, 500 Hz out, chosen with the person from the sEEG epilepsy literature, ``docs/p23_seeg_survey.md`` 2.5)::

    uV  ->  [S2: marked stretches treated]  ->  high-pass 0.5 Hz  ->  [notch 50 Hz (+ harmonics), off by default]  ->  low-pass 120 Hz
        ->  decimate by fs/out_fs  ->  reference (``montage``: average global / per shaft, bipolar, Laplacian, or none)

``main_filter`` (the high-pass is a 2nd order Butterworth, the low-pass a 6th order one):

* ``iir``     **causal**: the Butterworth filters run forward once; they start in the steady state of the first sample (no start-up transient from the DC offset); the phase
              is distorted (a spike comes out a little later, and not by the same time at every frequency).
* ``iir_zp``  **non-causal**: the same filters run forward and backward over the record (zero phase, like ``filtfilt``): no delay, no phase distortion, the amplitude response
              is squared, so the cut-offs are moved to make the -3 dB points land on the corners you asked for. Done block by block with a margin of ``max(10 s, 12 / high-pass)``
              on both sides (the transients of the block ends die out inside the margin; tested against the one-shot ``sosfiltfilt``); the record's own ends are padded as
              ``sosfiltfilt`` does.
* ``fir``     **non-causal**: a linear-phase Kaiser-window low-pass (the anti-alias filter, applied before the decimation) and a Kaiser-window high-pass at the decimated rate,
              each tuned so that its -3 dB point is at the requested corner, 60 dB stop band, transition width = the corner for the high-pass and a quarter of it (>= 4 Hz) for the
              low-pass. Its delay is taken out afterwards (uses up to a few seconds of the future): the timing of spikes is not shifted, at the price of ringing before as well as
              after a sharp transient. The ends of the record are extended with the first / last value.

A notch, when on, is a causal IIR notch (zero phase with ``iir_zp``). The notch is off by default: the contacts of the 5-6 data carry no 50 Hz line (``p23`` 1.5), and ACNS /
Landre advise looking at the recording without a notch first; a line is reported by the quality aids instead. Every contact the person removed is left out of the chain
and of the reference.

Marked stretches (``seeg.marks``): what the person chose for a kind of mark (``zero``, ``hold``, ``neighbours``, ``linear``) is done to the raw samples of those stretches
before any filter (both branches see the same treated signal); ``zero`` also zeroes the output there and takes the contact out of the reference at those moments.

HFO branch (optional, **stored**): the ORIGINAL signal (not the main chain's output) through its own band-pass, decimated to ``hfo_out_fs`` and referenced like the main
band, rows named like the main band's in a file of their own. ``hfo_filter``:

* ``fir``         **non-causal**: linear-phase equiripple FIR (ripple 80-240 Hz / fast ripple 250-490 Hz after the multicentre protocol, or a custom band); its constant delay is
                  taken out afterwards, so a sample uses up to ``delay`` (a fraction of a second) of the future.
* ``fir_causal``  **causal**: the same FIR, the delay is NOT taken out: the output lags the signal by ``lag_s`` (in ``result.json``; the viewer shows it as it is).
* ``iir``         **causal**: a Butterworth band-pass (a 4th order high-pass and a 4th order low-pass at the band's edges), phase distorted. IIR filters ring more on sharp
                  transients and make false ripples more likely (Benar 2010).
* ``iir_zp``      **non-causal**: the same Butterworth band-pass forward and backward (zero phase), margin ``max(2 s, 12 / low edge)``.

Chunked streaming gives the same result for any chunk size (tested against the one-shot filters).
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from scipy import signal

from . import marks
from .montage import Montage, MontageSpec, build
from .record import SeegRecord

HFO_PRESETS = {"ripple": dict(passband=(80.0, 240.0), stopband=(70.0, 250.0)), "fast_ripple": dict(passband=(250.0, 490.0), stopband=(240.0, 500.0))}
RESULT_VERSION = 3  # 2: FIR main band, bridged stretches; 3: zero-phase IIR, HFO filter choice, zero / hold / neighbours / linear treatments, Laplacian, causality report
MAIN_FILTERS = ("iir", "iir_zp", "fir")
HFO_FILTERS = ("fir", "fir_causal", "iir_zp", "iir")
FILTER_TEXT = {"iir": "因果 IIR（Butterworth）", "iir_zp": "零相位 IIR（Butterworth 前后各滤一次）", "fir": "线性相位 FIR（延迟事后拿掉）",
               "fir_causal": "因果 FIR（延迟保留，输出比信号晚）"}
FILTER_CAUSAL = {"iir": True, "iir_zp": False, "fir": False, "fir_causal": True}
FIR_ATTEN_DB = 60.0
FIR_MAX_TAPS = 200_000


class Cancelled(Exception):
    pass


@dataclass
class ProcessParams:
    highpass_hz: float | None = 0.5
    notch_hz: float | None = None  # None: no notch
    notch_harmonics: bool = False
    lowpass_hz: float = 120.0
    out_fs: float = 500.0
    montage: MontageSpec = field(default_factory=MontageSpec)
    hfo_enabled: bool = False
    hfo_preset: str = "ripple"  # ripple | fast_ripple | custom
    hfo_band: tuple[float, float] | None = None  # custom pass band
    hfo_out_fs: float = 1000.0
    main_filter: str = "iir"  # iir (causal) | iir_zp (zero phase) | fir (linear phase, delay taken out)
    hfo_filter: str = "fir_causal"  # fir | fir_causal | iir_zp | iir  (see the module's description)
    stim_handling: str = "keep"  # keep | zero | hold | neighbours | linear   (S2, for the stimulation marks)
    stim_scope: str = "marked"  # marked | near2 | all
    bad_handling: str = "keep"  # keep | zero | hold | neighbours | linear   (S2, for the other marks: saturation, flat, the person's own)

    def to_json(self) -> dict:
        d = asdict(self)
        d["montage"] = self.montage.to_json()
        d["hfo_band"] = list(self.hfo_band) if self.hfo_band else None
        return d

    @classmethod
    def from_json(cls, d: dict | None) -> "ProcessParams":
        d = dict(d or {})
        if d and "hfo_filter" not in d:
            d["hfo_filter"] = "fir"  # (parameters saved before the choice existed: the HFO band was the delay-compensated FIR)
        for k in ("stim_handling", "bad_handling"):
            d[k] = marks.LEGACY_HANDLING.get(d.get(k), d.get(k, "keep"))
        d["montage"] = MontageSpec.from_json(d.get("montage"))
        if d.get("hfo_band"):
            d["hfo_band"] = tuple(d["hfo_band"])
        return cls(**d)

    def problems(self, fs: float) -> list[str]:
        out = []
        q = fs / self.out_fs
        if abs(q - round(q)) > 1e-6 or q < 1:
            out.append(f"输出采样率 {self.out_fs:g} Hz 必须能整除记录采样率 {fs:g} Hz")
        if self.lowpass_hz >= self.out_fs / 2:
            out.append("低通必须低于输出采样率的一半")
        if self.highpass_hz is not None and self.highpass_hz >= self.lowpass_hz:
            out.append("高通必须低于低通")
        if self.notch_hz is not None and self.notch_hz >= fs / 2:
            out.append("陷波频率必须低于奈奎斯特频率")
        if self.hfo_filter not in HFO_FILTERS:
            out.append(f"HFO 滤波器 {self.hfo_filter!r} 不认识")
        if self.main_filter not in MAIN_FILTERS:
            out.append(f"主频带滤波器 {self.main_filter!r} 不认识")
        elif self.main_filter == "fir" and q >= 1:
            w_lp = fir_widths(self.highpass_hz, self.lowpass_hz)[1]
            if self.lowpass_hz + w_lp >= self.out_fs - self.lowpass_hz:
                out.append("FIR 的低通过渡带会折叠进通带：低通要再低一些，或输出采样率再高一些")
            if self.highpass_hz is not None and fir_taps(self.highpass_hz, self.out_fs) > FIR_MAX_TAPS:
                out.append(f"FIR 高通 {self.highpass_hz:g} Hz 需要太多个系数（过渡带 = 截止频率）：用较高的高通，或改用 IIR")
        for key, ok in (("stim_handling", marks.STIM_HANDLING), ("stim_scope", marks.STIM_SCOPE), ("bad_handling", marks.BAD_HANDLING)):
            if getattr(self, key) not in ok:
                out.append(f"{key} = {getattr(self, key)!r} 不认识")
        if self.hfo_enabled:
            if self.hfo_preset not in (*HFO_PRESETS, "custom"):
                out.append(f"HFO 预设 {self.hfo_preset!r} 不认识")
            try:
                pb, sb = hfo_bands(self)
                if sb[1] > self.hfo_out_fs / 2 or sb[1] > fs / 2:  # (the stop band may start at the output's Nyquist: the fast-ripple protocol has it at 500 Hz for 1000 Hz)
                    out.append("HFO 带通的上阻带必须低于输出采样率的一半")
                q2 = fs / self.hfo_out_fs
                if abs(q2 - round(q2)) > 1e-6 or q2 < 1:
                    out.append(f"HFO 输出采样率 {self.hfo_out_fs:g} Hz 必须能整除记录采样率 {fs:g} Hz")
            except ValueError as e:
                out.append(str(e))
        return out


def hfo_bands(p: ProcessParams) -> tuple[tuple[float, float], tuple[float, float]]:
    """(pass band, stop edges) of the HFO band-pass."""
    if p.hfo_preset in HFO_PRESETS:
        d = HFO_PRESETS[p.hfo_preset]
        return d["passband"], d["stopband"]
    if not p.hfo_band or not (0 < p.hfo_band[0] < p.hfo_band[1]):
        raise ValueError("自定义 HFO 带通需要 0 < 下限 < 上限")
    lo, hi = p.hfo_band
    return (lo, hi), (max(lo - 10.0, 1.0), hi + 10.0)


PRESET_KEYS = ("main_filter", "hfo_filter", "highpass_hz", "lowpass_hz", "out_fs", "notch_hz", "notch_harmonics", "hfo_out_fs", "stim_handling", "stim_scope", "bad_handling")
PRESETS = {
    "causal": dict(label="因果", main_filter="iir", hfo_filter="fir_causal", highpass_hz=0.5, lowpass_hz=120.0, out_fs=500.0, notch_hz=None, notch_harmonics=False, hfo_out_fs=1000.0,
                   stim_handling="keep", stim_scope="marked", bad_handling="keep",
                   text="只用过去的采样：因果 IIR（Butterworth）；HFO 用因果 FIR（延迟保留，输出比信号晚）；标出的段只标出。适合要在线/前瞻使用的处理，也是最保守的看法。"),
    "retro": dict(label="非因果", main_filter="fir", hfo_filter="fir", highpass_hz=0.5, lowpass_hz=120.0, out_fs=500.0, notch_hz=None, notch_harmonics=False, hfo_out_fs=1000.0,
                  stim_handling="keep", stim_scope="marked", bad_handling="keep",
                  text="离线回顾：线性相位 FIR（延迟事后拿掉，棘波和 HFO 的时刻不被滤波器移动）；标出的段只标出。用到几秒的将来，不能用于实时。"),
}


def apply_preset(p: "ProcessParams", name: str) -> "ProcessParams":
    """A copy of ``p`` with the preset's filters, band, sampling and S2 choices; the reference, the HFO on/off and band, and the removed contacts are left as they are."""
    if name not in PRESETS:
        raise ValueError(f"unknown preset {name!r}")
    q = ProcessParams.from_json(p.to_json())
    for k in PRESET_KEYS:
        setattr(q, k, PRESETS[name][k])
    return q


def preset_of(p: "ProcessParams") -> str:
    """The preset whose values ``p`` has (all of ``PRESET_KEYS``), or "" when the person changed something."""
    for name, d in PRESETS.items():
        if all(getattr(p, k) == d[k] for k in PRESET_KEYS):
            return name
    return ""


def causality(p: "ProcessParams") -> dict:
    """Is the processing causal, part by part? {causal: bool, items: [{part, kind, text}]}. ``kind``: ``causal`` (the output at t uses inputs up to t only), ``range`` (the values
    are causal but which stretches are treated was decided with hindsight), ``noncausal`` (uses the future), ``note`` (a decision made afterwards by the person: not counted).
    ``causal`` is true when no item is ``range`` or ``noncausal``."""
    items = []

    def add(part, kind, text):
        items.append(dict(part=part, kind=kind, text=text))

    hp = p.highpass_hz
    if p.main_filter == "iir":
        add("主频带滤波", "causal", "Butterworth IIR 只往前滤一遍，只用过去的采样（相位有失真：棘波略晚，各频率晚的不一样）")
    elif p.main_filter == "iir_zp":
        add("主频带滤波", "noncausal", f"零相位 Butterworth：前后各滤一遍，每个输出都用到将来的采样（约 {max(10.0, 12.0 / hp) if hp else 5.0:.0f} 秒以内的拖尾）")
    else:
        add("主频带滤波", "noncausal", "线性相位 FIR：延迟（几秒）事后拿掉，每个输出用到这么远的将来")
    if p.notch_hz:
        add("陷波", "noncausal" if p.main_filter == "iir_zp" else "causal", "零相位（和主频带一起前后各滤一遍）" if p.main_filter == "iir_zp" else "因果 IIR 陷波")
    add("参考", "causal", f"{p.montage.label()}：每个采样只用同一时刻各触点的值")
    for what, h in (("电刺激段", p.stim_handling), ("其他标出段", p.bad_handling)):
        if h == "keep":
            continue
        kind = marks.CAUSALITY[h]
        text = {"exclude": "信号不改，这段时间触点不进参考（平均里不含它，含它的双极对 / Laplacian 行带掩码）。值只用同一时刻，但哪些段要排除是事后判定的",
                "zero": "输出置零、触点不进参考；原始段先保持上一个值。值只用过去，但哪些段要处理是事后判定的（平直要看到 1 秒才知道、限幅段合并 0.25 秒、刺激窗口含开始前 1 秒）",
                "hold": "原始段保持上一个值。值只用过去，但哪些段要处理是事后判定的",
                "neighbours": "原始段换成同轴邻点（同一时刻）的平均，接上本触点段前的水平。值只用过去和同一时刻，但哪些段要处理是事后判定的",
                "linear": "原始段换成两端采样之间的直线：用到了段结束后的采样；段的范围也是事后判定的"}[h]
        add(what + "：" + marks.HANDLING_TEXT[h], kind, text)
    if p.hfo_enabled:
        f = p.hfo_filter
        text = {"fir": "线性相位 FIR，延迟事后拿掉：每个输出用到约 0.1–0.3 秒的将来", "fir_causal": "同一个 FIR，延迟保留：只用过去，但输出比信号晚（result.json 里的 lag_s）",
                "iir": "Butterworth 带通只往前滤一遍：只用过去；相位有失真，尖锐瞬态后振铃更大，更容易出假涟波（Bénar 2010）", "iir_zp": "Butterworth 带通前后各滤一遍：用到将来的采样"}[f]
        add("HFO 滤波：" + FILTER_TEXT[f], "causal" if FILTER_CAUSAL[f] else "noncausal", text)
    add("去掉的触点", "note", "整段记录由人事后看时频图决定；用在线处理时要事先定好触点")
    return dict(causal=all(i["kind"] in ("causal", "note") for i in items), items=items)


def design_hfo_fir(fs: float, passband: tuple[float, float], stopband: tuple[float, float]) -> np.ndarray:
    """Equiripple linear-phase band-pass (Remez), odd length. ``stopband``: the two stop edges (below and above the pass band). Designed once per set of numbers (the
    viewer's windows of a stage asked for it again at every window); every caller gets its own copy."""
    return _design_hfo_fir(float(fs), tuple(float(x) for x in passband), tuple(float(x) for x in stopband)).copy()


@functools.lru_cache(maxsize=16)
def _design_hfo_fir(fs: float, passband: tuple[float, float], stopband: tuple[float, float]) -> np.ndarray:
    tw = min(passband[0] - stopband[0], stopband[1] - passband[1])
    numtaps = int(np.ceil(4.0 * fs / tw)) | 1
    return signal.remez(numtaps, [0, stopband[0], passband[0], passband[1], stopband[1], fs / 2], [0, 1, 0], weight=[3, 1, 3], fs=fs, maxiter=200)


def _notch_sos(p: ProcessParams, fs: float) -> np.ndarray | None:
    secs = []
    f = p.notch_hz
    while f and f < fs / 2 - 1.0:
        secs.append(signal.tf2sos(*signal.iirnotch(f, 30.0, fs=fs)))
        if not p.notch_harmonics:
            break
        f += p.notch_hz
    return np.vstack(secs) if secs else None


def _corner(f: float, order: int, highpass: bool, zero_phase: bool) -> float:
    """The cut-off to give a Butterworth filter of ``order`` so that the response is -3 dB at ``f``: as it is when the filter runs once; when it runs forward and backward the
    amplitude is the single-pass POWER gain, so the cut-off is moved (the -3 dB point of ``filtfilt`` with the same cut-off would be at -6 dB)."""
    if not zero_phase:
        return f
    r = (2 ** 0.5 - 1) ** (1.0 / (2 * order))  # (0.4142 ** (1 / 2N))
    return f * r if highpass else f / r


def main_cascade(p: ProcessParams, fs: float, zero_phase: bool = False) -> np.ndarray:
    """The IIR cascade of the main band as second-order sections (``zero_phase``: with the cut-offs corrected for a forward-backward pass)."""
    secs = []
    if p.highpass_hz:
        secs.append(signal.butter(2, _corner(p.highpass_hz, 2, True, zero_phase), "highpass", fs=fs, output="sos"))
    if p.notch_hz:
        nsos = _notch_sos(p, fs)
        if nsos is not None:
            secs.append(nsos)
    secs.append(signal.butter(6, _corner(p.lowpass_hz, 6, False, zero_phase), "lowpass", fs=fs, output="sos"))
    return np.vstack(secs)


def hfo_cascade(passband: tuple[float, float], fs: float, zero_phase: bool = False) -> np.ndarray:
    """The Butterworth band-pass of the HFO band (4th order high-pass at the low edge + 4th order low-pass at the high edge)."""
    lo, hi = passband
    return np.vstack([signal.butter(4, _corner(lo, 4, True, zero_phase), "highpass", fs=fs, output="sos"), signal.butter(4, _corner(hi, 4, False, zero_phase), "lowpass", fs=fs, output="sos")])


def margin_s(highpass: float | None, floor: float, cycles: float = 12.0) -> float:
    """The margin on both sides of a block that is filtered forward and backward: the transients of the block's ends are gone inside it."""
    return max(floor, cycles / highpass) if highpass else floor


def zero_phase(sos: np.ndarray, x: np.ndarray, rows: int = 32) -> np.ndarray:
    y = np.empty_like(x)
    for i in range(0, x.shape[0], rows):
        y[i:i + rows] = signal.sosfiltfilt(sos, x[i:i + rows], axis=1)
    return y


def fir_widths(hp: float | None, lp: float) -> tuple[float, float]:
    """(high-pass, low-pass) transition widths of the FIR main band, Hz."""
    return (hp if hp else 0.0), max(0.25 * lp, 4.0)


def fir_taps(width: float, fs: float, atten: float = FIR_ATTEN_DB) -> int:
    n, _ = signal.kaiserord(atten, width / (fs / 2))
    return int(n) | 1


def _response(h: np.ndarray, f: float, fs: float) -> float:
    return float(abs(np.sum(h * np.exp(-2j * np.pi * f / fs * np.arange(len(h))))))


def _tuned(make, edge: float, fs: float, width: float, rising: bool) -> np.ndarray:
    """A Kaiser FIR whose -3 dB point (amplitude 0.7071) is at ``edge``: bisect the cut-off around it (the cut-off of a window design is its -6 dB point)."""
    lo, hi = edge - width, edge + width
    if rising:
        lo = max(lo, edge * 0.05)
    h = make(edge)
    for _ in range(28):
        mid = (lo + hi) / 2
        h = make(mid)
        more = _response(h, edge, fs) > 0.70710678
        # high-pass: a higher cut-off lowers the response at the edge; low-pass: a higher cut-off raises it
        if more == rising:
            lo = mid
        else:
            hi = mid
    return h


def design_main_fir(fs: float, q: int, hp: float | None, lp: float) -> tuple[np.ndarray, np.ndarray | None]:
    """(low-pass at ``fs``, high-pass at ``fs / q`` or None): linear-phase Kaiser FIRs, 60 dB stop band, -3 dB at the corners. The low-pass is made so that its delay is a
    whole number of output samples (a multiple of ``q``), which keeps the decimated stream on the record's own sample grid. Designed once per set of numbers (the -3 dB
    corners are found by 28 bisection steps: the viewer's every window of a stage did that again); every caller gets its own copy."""
    h1, h2 = _design_main_fir(float(fs), int(q), None if hp is None else float(hp), float(lp))
    return h1.copy(), None if h2 is None else h2.copy()


@functools.lru_cache(maxsize=16)
def _design_main_fir(fs: float, q: int, hp: float | None, lp: float) -> tuple[np.ndarray, np.ndarray | None]:
    w_hp, w_lp = fir_widths(hp, lp)
    n1, beta1 = signal.kaiserord(FIR_ATTEN_DB, w_lp / (fs / 2))
    n1 = 2 * q * int(np.ceil(n1 / (2 * q))) + 1  # (n1 - 1) / 2 is a multiple of q
    h1 = _tuned(lambda fc: signal.firwin(n1, fc, window=("kaiser", beta1), fs=fs), lp, fs, w_lp, rising=False)
    h2 = None
    if hp:
        fs2 = fs / q
        n2, beta2 = signal.kaiserord(FIR_ATTEN_DB, w_hp / (fs2 / 2))
        n2 = int(n2) | 1
        h2 = _tuned(lambda fc: signal.firwin(n2, fc, window=("kaiser", beta2), pass_zero=False, fs=fs2), hp, fs2, w_hp, rising=True)
    return h1, h2


class _Iir:
    """Streaming sos cascade; starts in the steady state of the first sample of each row."""

    def __init__(self, sos: np.ndarray):
        self.sos, self.zi = sos, None

    def push(self, x: np.ndarray) -> np.ndarray:
        if self.zi is None:
            self.zi = signal.sosfilt_zi(self.sos)[:, None, :] * x[:, 0][None, :, None]
        y, self.zi = signal.sosfilt(self.sos, x, axis=1, zi=self.zi)
        return y


class _Fir:
    """Streaming causal FIR by FFT convolution (overlap-save): output k belongs to input k, filter delay ``(L-1)//2`` not yet removed."""

    def __init__(self, taps: np.ndarray, rows: int):
        self.taps = taps
        self.tail = np.zeros((rows, len(taps) - 1))
        self.delay = (len(taps) - 1) // 2

    def push(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.tail, x], axis=1)
        y = np.empty((buf.shape[0], buf.shape[1] - len(self.taps) + 1))
        for i in range(0, buf.shape[0], 24):  # (a block of rows at a time: bounded memory for 200 rows and long filters)
            y[i:i + 24] = signal.fftconvolve(buf[i:i + 24], self.taps[None, :], mode="valid", axes=1)
        self.tail = buf[:, buf.shape[1] - (len(self.taps) - 1):]
        return y


class _Drop:
    """Drops the first ``n`` samples of a stream (the delay of a linear-phase FIR)."""

    def __init__(self, n: int):
        self.n = n

    def push(self, x: np.ndarray) -> np.ndarray:
        k = min(self.n, x.shape[1])
        self.n -= k
        return x[:, k:]


class _Decimate:
    """Keeps the samples of the stream whose global index is a multiple of q."""

    def __init__(self, q: int):
        self.q, self.seen = q, 0

    def push(self, x: np.ndarray) -> np.ndarray:
        first = (-self.seen) % self.q
        self.seen += x.shape[1]
        return x[:, first::self.q]


class _FirChain:
    """The FIR main band as a stream: low-pass -> drop its delay -> decimate by q -> high-pass at the low rate -> drop its delay. ``flush`` extends the input by its last
    value for as long as the delays are, so every sample of the record gets its output (``ceil(n / q)`` of them)."""

    def __init__(self, h1: np.ndarray, q: int, h2: np.ndarray | None, rows: int):
        self.f1, self.dec = _Fir(h1, rows), _Decimate(q)
        self.drop1 = _Drop(self.f1.delay)
        self.f2 = _Fir(h2, rows) if h2 is not None else None
        self.drop2 = _Drop(self.f2.delay) if self.f2 is not None else None
        self.last_in = self.last_mid = None

    def _stage2(self, y: np.ndarray) -> np.ndarray:
        if self.f2 is None or not y.shape[1]:
            return y
        self.last_mid = y[:, -1].copy()
        return self.drop2.push(self.f2.push(y))

    def push(self, x: np.ndarray) -> np.ndarray:
        self.last_in = x[:, -1].copy()
        return self._stage2(self.dec.push(self.drop1.push(self.f1.push(x))))

    def flush(self) -> np.ndarray:
        out = self._stage2(self.dec.push(self.drop1.push(self.f1.push(np.repeat(self.last_in[:, None], self.f1.delay, axis=1)))))
        if self.f2 is not None:
            out = np.concatenate([out, self.drop2.push(self.f2.push(np.repeat(self.last_mid[:, None], self.f2.delay, axis=1)))], axis=1)
        return out


class _Writer:
    def __init__(self, path: Path, rows: int, total: int, dtype):
        self.mm = np.lib.format.open_memmap(path, mode="w+", dtype=dtype, shape=(rows, total))
        self.at, self.total = 0, total

    def write(self, y: np.ndarray) -> None:
        if y.shape[1]:
            if self.at + y.shape[1] > self.total:
                raise RuntimeError("more output samples than planned")
            self.mm[:, self.at:self.at + y.shape[1]] = y
            self.at += y.shape[1]

    def abort(self) -> None:
        self.mm = None  # (release the file: it cannot be deleted while mapped)

    def close(self) -> None:
        if self.at != self.total:
            raise RuntimeError(f"wrote {self.at} of {self.total} output samples")
        self.mm.flush()
        del self.mm


def _post_montage(tmp: Path, out: _Writer, mont: Montage, zero: dict[str, list[tuple[int, int]]], kept: list[str], q: int, shift: int, block: int = 60000,
                  excluded: dict[str, list[tuple[int, int]]] | None = None) -> None:
    """Second pass, only when some stretch is ``zero`` or ``exclude``: the electrode-domain result is read back and the reference applied with those contacts left out at
    those moments (``zero`` also zeroes them). An output sample j belongs to input time j * q (minus ``shift`` input samples for an output that lags)."""
    src = np.load(tmp, mmap_mode="r")
    total = src.shape[1]
    row_of = {c: i for i, c in enumerate(kept)}

    def at_out(iv):
        return {row_of[c]: [(-(-(s + shift) // q), -(-(e + shift) // q)) for s, e in v] for c, v in (iv or {}).items() if c in row_of}

    def mask(spans, shape, j0, j1):
        m = np.zeros(shape, bool)
        for row, ivs in spans.items():
            for a, b in ivs:
                if b > j0 and a < j1:
                    m[row, max(a, j0) - j0:min(b, j1) - j0] = True
        return m

    zo, ex = at_out(zero), at_out(excluded)
    for j0 in range(0, total, block):
        j1 = min(total, j0 + block)
        x = np.asarray(src[:, j0:j1], np.float64)
        out.write(mont.apply(x, mask(zo, x.shape, j0, j1), mask(ex, x.shape, j0, j1) if ex else None))
    del src


def process_record(record: SeegRecord, params: ProcessParams, left_out: set[str] | frozenset[str], out_dir: str | Path, *, chunk_s: float = 30.0,
                   progress=None, cancelled=lambda: False, store_dtype=np.float32, extra: dict | None = None,
                   intervals: dict[str, list[tuple[int, int, str]]] | None = None) -> dict:
    """Runs the chain over the whole record and writes ``main.npy`` (+ ``hfo.npy``) and ``result.json`` into ``out_dir`` (replaced atomically). Returns result.json's content."""
    t0 = time.time()
    fs = record.fs
    probs = params.problems(fs)
    if probs:
        raise ValueError("; ".join(probs))
    contacts = record.contacts
    left = set(left_out) & set(contacts)
    kept = [c for c in contacts if c not in left]
    if not kept:
        raise ValueError("no contact left to process")
    no_gain = [c for c in kept if record.gain(c) is None]
    if no_gain:
        raise ValueError(f"no verified gain for {no_gain[:5]}: cannot scale to uV")
    mont: Montage = build(params.montage, contacts, record.shafts, left)
    if not mont.names:
        raise ValueError("the reference gives no row (" + "; ".join(mont.dropped[:3]) + ")")
    iv = {c: v for c, v in (intervals or {}).items() if c in kept}
    zero_iv = marks.zero_intervals(iv)
    excl_iv = {c: [(s, e) for s, e, m in v if m == "exclude"] for c, v in iv.items() if any(m == "exclude" for _, _, m in v)}
    post = bool(zero_iv) or bool(excl_iv)  # (a contact that is zeroed or excluded leaves the reference at those moments: the reference is applied in a second pass)
    n = record.samples
    q = int(round(fs / params.out_fs))
    n_main = -(-n // q)
    out_dir = Path(out_dir)
    part = out_dir.with_name(out_dir.name + ".partial")
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    rows = len(kept)
    mf = params.main_filter
    margin = 0
    notch = iir = dec = chain = sos_zp = None
    main_info: dict = {}
    if mf == "fir":
        h1, h2 = design_main_fir(fs, q, params.highpass_hz, params.lowpass_hz)
        chain = _FirChain(h1, q, h2, rows)
        nsos = _notch_sos(params, fs) if params.notch_hz else None
        notch = _Iir(nsos) if nsos is not None else None
        main_info = dict(taps=[len(h1), len(h2) if h2 is not None else 0], delay_s=chain.f1.delay / fs + (chain.f2.delay * q / fs if chain.f2 is not None else 0.0))
    elif mf == "iir_zp":
        sos_zp = main_cascade(params, fs, zero_phase=True)
        dec = _Decimate(q)
        margin = max(margin, int(fs * margin_s(params.highpass_hz, 5.0 if not params.highpass_hz else 10.0)))
        main_info = dict(margin_s=margin / fs)
    else:
        iir, dec = _Iir(main_cascade(params, fs)), _Decimate(q)
    tmp_main = part / "_main_electrodes.npy"
    wm = _Writer(part / "main.npy", len(mont.names), n_main, store_dtype)
    tm = _Writer(tmp_main, rows, n_main, store_dtype) if post else None
    hfo = None
    wh = th = None
    hf = params.hfo_filter if params.hfo_enabled else None
    if hf:
        pb, sb = hfo_bands(params)
        q2 = int(round(fs / params.hfo_out_fs))
        n_hfo = -(-n // q2)
        dec2 = _Decimate(q2)
        hfir = hdrop = hiir = hsos_zp = None
        hinfo: dict = {}
        if hf in ("fir", "fir_causal"):
            taps = design_hfo_fir(fs, pb, sb)
            hfir = _Fir(taps, rows)
            if hf == "fir":
                hdrop = _Drop(hfir.delay)
                hinfo = dict(taps=len(taps), delay_s=hfir.delay / fs)
            else:
                hinfo = dict(taps=len(taps), lag_s=hfir.delay / fs)
        elif hf == "iir":
            hiir = _Iir(hfo_cascade(pb, fs))
        else:
            hsos_zp = hfo_cascade(pb, fs, zero_phase=True)
            margin = max(margin, int(fs * margin_s(pb[0], 2.0)))
            hinfo = dict(margin_s=margin_s(pb[0], 2.0))
        wh = _Writer(part / "hfo.npy", len(mont.names), n_hfo, store_dtype)
        th = _Writer(part / "_hfo_electrodes.npy", rows, n_hfo, store_dtype) if post else None
        hfo = dict(passband=list(pb), stopband=list(sb), out_fs=params.hfo_out_fs, samples=n_hfo, filter=hf, causal=FILTER_CAUSAL[hf], **hinfo)
    chunk = max(int(round(chunk_s * fs)), 1)
    first = None
    treated = 0

    def emit(kind: str, y: np.ndarray) -> None:
        if kind == "main":
            (tm.write(y) if post else wm.write(mont.apply(y)))
        else:
            (th.write(y) if post else wh.write(mont.apply(y)))

    try:
        for a in range(0, n, chunk):
            if cancelled():
                raise Cancelled(record.id)
            b = min(n, a + chunk)
            a0, b0 = max(0, a - margin), min(n, b + margin)  # (the margin is only read for a zero-phase filter, which needs the signal on both sides)
            x = record.read_uv(a0, b0, kept).astype(np.float64)
            if iv:
                treated += marks.treat_chunk(record, x, a0, kept, iv, record.shafts)
            if first is None:
                first = x[:, 0].copy()
            core = slice(a - a0, b - a0)
            xc = x[:, core]
            if mf == "fir":
                y = chain.push((notch.push(xc) if notch is not None else xc) - first[:, None])
                emit("main", y if params.highpass_hz else y + first[:, None])
            elif mf == "iir_zp":
                y = zero_phase(sos_zp, x - first[:, None])[:, core]
                emit("main", dec.push(y if params.highpass_hz else y + first[:, None]))
            else:
                emit("main", dec.push(iir.push(xc)))
            if hf:
                if hf == "fir":
                    y2 = dec2.push(hdrop.push(hfir.push(xc - first[:, None])))
                elif hf == "fir_causal":
                    y2 = dec2.push(hfir.push(xc - first[:, None]))
                elif hf == "iir":
                    y2 = dec2.push(hiir.push(xc - first[:, None]))
                else:
                    y2 = dec2.push(zero_phase(hsos_zp, x - first[:, None])[:, core])
                emit("hfo", y2)
            if progress:
                progress(b / n * (0.9 if post else 1.0))
        if mf == "fir":
            y = chain.flush()
            emit("main", y if params.highpass_hz else y + first[:, None])
        if hf == "fir":  # the last ``delay`` samples of the delay-compensated stream: push zeros through the filter (zero extension at the end)
            emit("hfo", dec2.push(hdrop.push(hfir.push(np.zeros((rows, hfir.delay))))))
        if post:
            tm.close()
            _post_montage(tmp_main, wm, mont, zero_iv, kept, q, 0, excluded=excl_iv)
            if hf:
                th.close()
                _post_montage(part / "_hfo_electrodes.npy", wh, mont, zero_iv, kept, q2, int(round(hfo.get("lag_s", 0.0) * fs)), excluded=excl_iv)
            for f in ("_main_electrodes.npy", "_hfo_electrodes.npy"):
                (part / f).unlink(missing_ok=True)
        wm.close()
        if hf:
            wh.close()
    except BaseException:
        for w in (wm, tm, wh, th):
            if w is not None:
                w.abort()
        shutil.rmtree(part, ignore_errors=True)
        raise
    by_method: dict[str, int] = {}
    for v in iv.values():
        for _, _, m in v:
            by_method[m] = by_method.get(m, 0) + 1
    cz = causality(params)
    filt_text = {"iir": "Butterworth IIR (causal)", "iir_zp": "Butterworth IIR forward-backward (zero phase, non-causal)",
                 "fir": "linear-phase FIR (Kaiser window, low-pass + decimation, high-pass), delay taken out: retrospective"}[mf]
    res = dict(version=RESULT_VERSION, record=record.id, params=params.to_json(), fs_in=fs, samples_in=n, left_out=sorted(left), kept=kept,
               rows=mont.names, montage=params.montage.label(), dropped=mont.dropped, groups=mont.groups,
               main=dict(fs=params.out_fs, samples=n_main, band=[params.highpass_hz, params.lowpass_hz], notch=None if not params.notch_hz else dict(hz=params.notch_hz, harmonics=params.notch_harmonics),
                         filter_kind=mf, filter=filt_text, causal=FILTER_CAUSAL[mf], **main_info),
               handling=dict(stim=params.stim_handling, scope=params.stim_scope, bad=params.bad_handling, contacts=len(iv), stretches=sum(len(v) for v in iv.values()),
                             seconds=round(sum(e - s for v in iv.values() for s, e, _ in v) / fs, 1), by_method=by_method),
               hfo=None if hfo is None else dict(hfo, filter_text=FILTER_TEXT[hf]),
               causality=cz, causal_overall=cz["causal"], preset=preset_of(params),
               signal_sha256=record.meta.get("extraction", {}).get("signal_sha256", ""), seconds=round(time.time() - t0, 2), **(extra or {}))
    (part / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    aside = out_dir.with_name(out_dir.name + ".old")
    if aside.exists():
        shutil.rmtree(aside, ignore_errors=True)
    if out_dir.exists():
        try:
            os.replace(out_dir, aside)  # atomic: when a viewer still maps the old result (Windows) this fails and the old result is left whole
        except PermissionError as e:
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError("旧的处理结果还被打开着（查看器占用），先放开它再重新处理；旧结果没有动") from e
    os.replace(part, out_dir)
    shutil.rmtree(aside, ignore_errors=True)
    return res
