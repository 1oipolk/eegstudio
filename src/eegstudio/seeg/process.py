"""The sEEG processing chain: high-pass, (notch), low-pass + decimation, reference, and the HFO band-pass branch (Qt-free, streaming, bounded memory).

Main band (default 0.5-120 Hz, 500 Hz out, chosen with the person from the sEEG epilepsy literature, ``docs/p23_seeg_survey.md`` 2.5)::

    uV  ->  high-pass 0.5 Hz (2nd order Butterworth, causal)  ->  [notch 50 Hz (+ harmonics), off by default]  ->  low-pass (6th order Butterworth, causal)
        ->  decimate by fs/out_fs  ->  reference (``montage``: average global / per shaft, bipolar, or none)

The filters start in their steady state for the first sample (no start-up transient from the DC offset). The notch is off by default: the contacts of the 5-6 data
carry no 50 Hz line (``p23`` 1.5), and ACNS / Landre advise looking at the recording without a notch first; a line is reported by the quality aids instead.
Every contact the person removed is left out of the chain and of the reference.

The main band can also be a **linear-phase FIR** (``main_filter = "fir"``; the person's choice): a Kaiser-window low-pass (the anti-alias filter, applied before the
decimation) and a Kaiser-window high-pass at the decimated rate, each tuned so that its -3 dB point is at the requested corner (the convention of the Butterworth
filters), 60 dB stop-band attenuation, transition width = the corner for the high-pass and a quarter of it (>= 4 Hz) for the low-pass. Its delay is taken out afterwards, so
the band is **retrospective** (uses up to a few seconds of the future; ``result.json`` says so): the timing of spikes is not shifted by the filter, at the price of
ringing before as well as after a sharp transient. The ends of the record are extended with the first / last value. A notch, when on, stays the causal IIR notch.

Marked stretches (``seeg.marks``): when the person chose ``bridge`` for a kind of mark, the raw samples of those stretches are replaced by the straight line between their
neighbours before any filter (both branches see the same bridged signal).

HFO branch (optional, **stored**): the ORIGINAL signal (not the main chain's output) through its own linear-phase FIR band-pass (equiripple, ripple 80-240 Hz /
fast ripple 250-490 Hz after the multicentre protocol, or a custom band), decimated to ``hfo_out_fs`` and referenced like the main band, rows named ``<row>`` in a file of
their own. The FIR is applied causally and its constant delay is taken out afterwards, so a sample uses up to ``delay`` (a fraction of a second) of the future: this
branch is marked retrospective in ``result.json``. Linear-phase FIR is used because IIR filters ring more on sharp transients (Benar 2010, "false ripples").

Chunked streaming gives the same result for any chunk size (tested against the one-shot filters).
"""
from __future__ import annotations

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
RESULT_VERSION = 2  # 2: FIR main band, bridged stretches
MAIN_FILTERS = ("iir", "fir")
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
    main_filter: str = "iir"  # iir (causal Butterworth) | fir (linear phase, delay taken out)
    stim_handling: str = "keep"  # keep | bridge   (S2, for the stimulation marks)
    stim_scope: str = "marked"  # marked | near2 | all
    bad_handling: str = "keep"  # keep | bridge   (S2, for the other marks: saturation, flat, the person's own)

    def to_json(self) -> dict:
        d = asdict(self)
        d["montage"] = self.montage.to_json()
        d["hfo_band"] = list(self.hfo_band) if self.hfo_band else None
        return d

    @classmethod
    def from_json(cls, d: dict | None) -> "ProcessParams":
        d = dict(d or {})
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


def design_hfo_fir(fs: float, passband: tuple[float, float], stopband: tuple[float, float]) -> np.ndarray:
    """Equiripple linear-phase band-pass (Remez), odd length. ``stopband``: the two stop edges (below and above the pass band)."""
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


def main_cascade(p: ProcessParams, fs: float) -> np.ndarray:
    """The causal IIR cascade of the main band as second-order sections."""
    secs = []
    if p.highpass_hz:
        secs.append(signal.butter(2, p.highpass_hz, "highpass", fs=fs, output="sos"))
    if p.notch_hz:
        f = p.notch_hz
        while f < fs / 2 - 1.0:
            secs.append(signal.tf2sos(*signal.iirnotch(f, 30.0, fs=fs)))
            if not p.notch_harmonics:
                break
            f += p.notch_hz
    secs.append(signal.butter(6, p.lowpass_hz, "lowpass", fs=fs, output="sos"))
    return np.vstack(secs)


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
    whole number of output samples (a multiple of ``q``), which keeps the decimated stream on the record's own sample grid."""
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


def process_record(record: SeegRecord, params: ProcessParams, left_out: set[str] | frozenset[str], out_dir: str | Path, *, chunk_s: float = 30.0,
                   progress=None, cancelled=lambda: False, store_dtype=np.float32, extra: dict | None = None,
                   intervals: dict[str, list[tuple[int, int]]] | None = None) -> dict:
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
    n = record.samples
    q = int(round(fs / params.out_fs))
    n_main = -(-n // q)
    out_dir = Path(out_dir)
    part = out_dir.with_name(out_dir.name + ".partial")
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    rows = len(kept)
    use_fir = params.main_filter == "fir"
    if use_fir:
        h1, h2 = design_main_fir(fs, q, params.highpass_hz, params.lowpass_hz)
        chain = _FirChain(h1, q, h2, rows)
        nsos = _notch_sos(params, fs) if params.notch_hz else None
        notch = _Iir(nsos) if nsos is not None else None
        fir_info = dict(taps=[len(h1), len(h2) if h2 is not None else 0], delay_s=chain.f1.delay / fs + (chain.f2.delay * q / fs if chain.f2 is not None else 0.0))
        iir = dec = None
    else:
        iir, dec = _Iir(main_cascade(params, fs)), _Decimate(q)
    wm = _Writer(part / "main.npy", len(mont.names), n_main, store_dtype)
    hfo = None
    if params.hfo_enabled:
        pb, sb = hfo_bands(params)
        taps = design_hfo_fir(fs, pb, sb)
        q2 = int(round(fs / params.hfo_out_fs))
        n_hfo = -(-n // q2)
        fir, drop, dec2 = _Fir(taps, rows), None, _Decimate(q2)
        drop = _Drop(fir.delay)
        wh = _Writer(part / "hfo.npy", len(mont.names), n_hfo, store_dtype)
        hfo = dict(passband=list(pb), stopband=list(sb), taps=len(taps), delay_s=fir.delay / fs, out_fs=params.hfo_out_fs, samples=n_hfo)
    chunk = max(int(round(chunk_s * fs)), 1)
    first = None
    bridged = 0
    try:
        for a in range(0, n, chunk):
            if cancelled():
                raise Cancelled(record.id)
            b = min(n, a + chunk)
            x = record.read_uv(a, b, kept).astype(np.float64)
            if intervals:
                bridged += marks.bridge_chunk(record, x, a, kept, intervals)
            if first is None:
                first = x[:, 0].copy()
            if use_fir:
                y = chain.push((notch.push(x) if notch is not None else x) - first[:, None])
                wm.write(mont.apply(y if params.highpass_hz else y + first[:, None]))
            else:
                wm.write(mont.apply(dec.push(iir.push(x))))
            if hfo is not None:
                wh.write(mont.apply(dec2.push(drop.push(fir.push(x - first[:, None])))))
            if progress:
                progress(b / n)
        if use_fir:
            y = chain.flush()
            wm.write(mont.apply(y if params.highpass_hz else y + first[:, None]))
        if hfo is not None:  # the last ``delay`` samples of the delay-compensated stream: push zeros through the filter (zero extension at the end)
            wh.write(mont.apply(dec2.push(drop.push(fir.push(np.zeros((rows, fir.delay)))))))
        wm.close()
        if hfo is not None:
            wh.close()
    except BaseException:
        wm.abort()
        if hfo is not None:
            wh.abort()
        shutil.rmtree(part, ignore_errors=True)
        raise
    res = dict(version=RESULT_VERSION, record=record.id, params=params.to_json(), fs_in=fs, samples_in=n, left_out=sorted(left), kept=kept,
               rows=mont.names, montage=params.montage.label(), dropped=mont.dropped, groups=mont.groups,
               main=dict(fs=params.out_fs, samples=n_main, band=[params.highpass_hz, params.lowpass_hz], notch=None if not params.notch_hz else dict(hz=params.notch_hz, harmonics=params.notch_harmonics),
                         **(dict(causal=False, filter="linear-phase FIR (Kaiser window, low-pass + decimation, high-pass), delay taken out: retrospective", **fir_info) if use_fir
                            else dict(causal=True, filter="Butterworth IIR (causal)"))),
               handling=dict(stim=params.stim_handling, scope=params.stim_scope, bad=params.bad_handling, contacts=len(intervals or {}), stretches=sum(len(v) for v in (intervals or {}).values()),
                             seconds=round(sum(b - a for v in (intervals or {}).values() for a, b in v) / fs, 1)),
               hfo=None if hfo is None else dict(hfo, causal=False, filter="linear-phase FIR (Remez), delay taken out: retrospective by the delay"),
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
